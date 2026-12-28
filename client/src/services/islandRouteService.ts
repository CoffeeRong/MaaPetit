/** Main-window route owner. All UI surfaces use the same queue and receive the same acknowledgments. */
import { invoke } from '@tauri-apps/api/core';
import { emit } from '@tauri-apps/api/event';
import { toast } from 'sonner';
import { FIX_TTL_MS, STATUS_EVENT, type RouteCommand, type RouteStatus, type Itinerary } from '@/island/islandRoute';
import { startMinimapNavigation, stopMinimapNavigation } from './minimapNavService';

type State = RouteStatus['state'];

let recent: RouteStatus | undefined;
let active: Run | undefined;

function broadcast(status: RouteStatus) {
  recent = status;
  void emit(STATUS_EVENT, status).catch((err) => console.warn('Route status', err));
}

class Run {
  private status: RouteStatus;
  private timer?: ReturnType<typeof setTimeout>;
  private closing = false;
  private session = crypto.randomUUID();
  private expected = 1;

  constructor(private route: Itinerary, private legacy: boolean, private locateOnly = false) {
    this.status = {
      session_id: this.session, island_id: route.island_id, map_revision: route.map_revision,
      state: 'preparing', seq: 0, done: 0, skipped: 0,
      remaining: locateOnly ? 0 : (route.goals.length + Number(route.return_to_start)) * route.passes, legacy,
    };
  }

  private notify(state: State, reason?: string) {
    if (active !== this) return;
    this.status = { ...this.status, state, reason, locate_only: this.locateOnly };
    broadcast(this.status);
  }

  private publish(action: 'locate' | 'start' | 'replace' | 'skip', route: Itinerary) {
    return invoke<number>('publish_island_route', {
      route, sessionId: this.session, action, cursor: this.status.done + this.status.skipped,
    });
  }

  private receipt() {
    return invoke<RouteStatus | null>('get_island_route_status', { sessionId: this.session });
  }

  private belongsToRoute(ack: RouteStatus | null): ack is RouteStatus {
    return ack !== null && ack.session_id === this.session && ack.island_id === this.route.island_id
      && ack.map_revision === this.route.map_revision && ack.seq === this.expected;
  }

  private async poll() {
    try {
      const ack = await this.receipt();
      if (this.closing || active !== this || this.status.state === 'stopping') return;
      if (this.belongsToRoute(ack) &&
          (ack.state === 'running' || ack.state === 'locating') &&
          (ack.seq !== this.status.seq || ack.state !== this.status.state ||
           ack.done !== this.status.done || ack.remaining !== this.status.remaining)) {
        this.status = ack;
        this.notify(ack.state, ack.reason);
      }
    } catch (err) {
      console.warn('Route receipt', err);
    }
    if (!this.closing && active === this) this.timer = setTimeout(() => void this.poll(), 280);
  }

  async handle(command: Exclude<RouteCommand, { action: 'locate' | 'start' | 'subscribe' }>) {
    if (command.session !== this.session || this.closing || this.status.state === 'stopping') return;
    if (command.action === 'stop') {
      this.notify('stopping');
      stopMinimapNavigation();
      return;
    }
    if (this.legacy || this.status.state !== 'running') return;
    if (command.cursor !== this.status.done + this.status.skipped) {
      this.notify('running', 'WaypointChanged');
      return;
    }
    const updated = command.action === 'replace' ? command.route : this.route;
    if (updated.island_id !== this.route.island_id || updated.map_revision !== this.route.map_revision) {
      this.notify('running', 'MapChanged');
      return;
    }
    this.notify('replanning');
    this.expected++;
    try {
      const seq = await this.publish(command.action, updated);
      if (seq !== this.expected) throw new Error('StaleRequest');
      this.route = updated;
    } catch (err) {
      this.expected--;
      if (!this.closing && this.pendingReplan()) this.notify('running', String(err));
    }
  }

  private pendingReplan() {
    return this.status.state === 'replanning';
  }

  async run() {
    this.notify('preparing');
    const result: { state: State } = { state: 'failed' };
    let reason: string | undefined;
    try {
      await startMinimapNavigation({
        route: this.route,
        session: this.session,
        legacy: this.legacy, locateOnly: this.locateOnly,
        publish: async () => { if (!this.legacy) await this.publish(this.locateOnly ? 'locate' : 'start', this.route); },
        accepted: () => {
          this.notify(this.legacy ? 'running' : 'accepted');
          if (!this.legacy) void this.poll();
        },
        finished: (state, error) => {
          result.state = state === 'succeeded' ? 'arrived' : state;
          reason = error;
        },
      });
      this.closing = true;
      if (!this.legacy && ['arrived', 'failed'].includes(result.state)) {
        const ack = await this.receipt();
        if (this.belongsToRoute(ack)) {
          this.status = ack;
          if (this.locateOnly) {
            const valid = ack.state === 'located' && ack.overrides_revision === this.route.overrides_revision
              && ack.player && Number.isFinite(ack.player.x) && Number.isFinite(ack.player.y)
              && ack.observed_at_ms && Math.abs(Date.now() - ack.observed_at_ms) < FIX_TTL_MS;
            if (valid && result.state === 'arrived') {
              result.state = 'located';
            } else {
              result.state = 'failed';
              reason = ack.reason || reason || 'AnchorUnavailable';
            }
          } else if (ack.state !== 'arrived' || ack.remaining !== 0 || !(ack.done > 0)) {
            result.state = 'failed';
            reason = ack.reason || reason || 'StaleRequest';
          }
        } else {
          result.state = 'failed';
          reason ||= ack ? 'StaleRequest' : 'MissingReceipt';
        }
      }
    } catch (err) {
      reason = String(err);
      result.state = 'failed';
    } finally {
      this.closing = true;
      clearTimeout(this.timer);
      this.notify(result.state, reason);
      if (active === this) active = undefined;
    }
  }
}

export function stopActiveRoute() {
  if (active && recent) void active.handle({ action: 'stop', session: recent.session_id, cursor: recent.done + recent.skipped });
}

export function handleRouteCommand(command: RouteCommand) {
  if (command.action === 'subscribe') {
    if (recent) broadcast(recent);
  } else if (command.action === 'start' || command.action === 'locate') {
    if (active) {
      if (recent) broadcast(recent);
      toast.error('导航任务进行中，请修改剩余路线或先停止任务。');
      return;
    }
    active = new Run(command.route, command.action === 'start' && !!command.legacy, command.action === 'locate');
    void active.run();
  } else if (active) {
    void active.handle(command);
  }
}
