/** Mirror the host's direct-loopback policy before serializing a secret into an HTTP body. */
export function localManagement(origin: Location = window.location): boolean {
  return ['http:', 'https:'].includes(origin.protocol)
    && ['localhost', '127.0.0.1', '[::1]', '::1'].includes(origin.hostname.toLowerCase());
}

function supplied(value: unknown): boolean {
  if (!value) return false;
  if (typeof value === 'object') return Object.values(value).some(supplied);
  return typeof value !== 'string' || !!value.trim();
}

export function carriesCredentials(value: unknown): boolean {
  if (!value || typeof value !== 'object') return false;
  return Object.entries(value).some(([key, field]) => {
    if (key === 'externalNotification') {
      const channels = field?.configs;
      // Browser projections expose channel metadata only. Unknown connection fields are private.
      return Array.isArray(channels) && channels.some(channel => channel &&
        Object.entries(channel).some(([name, item]) =>
          !['id', 'type', 'enabled', 'format', 'legacyChannelIndex'].includes(name) && supplied(item)));
    }
    if (key === '__MXU_WEBHOOK_OPTION__') return supplied(field?.values?.url);
    if (key === '__MXU_LAUNCH_OPTION__') return supplied(field?.values?.args);
    if (key === 'preAction') return supplied(field?.args);
    if (key === 'preActions') return Array.isArray(field) && field.some(item => supplied(item?.args));
    if (key === 'proxy') return supplied(field?.url);
    if (['encryptedValues', 'githubPat', 'cdk', 'runResultWebhook'].includes(key)) {
      return supplied(field);
    }
    return carriesCredentials(field);
  });
}

export function checkTransport(path: string, body: unknown): void {
  const pathname = path.split('?')[0];
  const sensitive = pathname.startsWith('/credentials/') || pathname === '/updates/proxy'
    || pathname === '/sessions/revoke' || pathname.startsWith('/notifications/')
    || (pathname === '/config' && carriesCredentials(body));
  if (sensitive && !localManagement()) {
    throw Object.assign(new Error('Credential management requires a loopback connection'), { status: 403 });
  }
}
