// Test stub: any property access yields an async no-op.
export const maaService: any = new Proxy(
  {},
  {
    get: () => async () => undefined,
  },
);
