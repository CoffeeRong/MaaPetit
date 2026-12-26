/** Main-window route owner. All UI surfaces use the same queue and receive the same acknowledgments. */
import { invoke } from '@tauri-apps/api/core';
import { emit } from '@tauri-apps/api/event';
import { toast } from 'sonner';
import { STATUS_EVENT, type RouteCommand, type RouteStatus, type Itinerary } from '@/island/islandRoute';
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

  constructor(private route: Itinerary, private legacy: boolean) {
    this.status = {
      session_id: this.session, island_id: route.island_id, map_revision: route.map_revision,
      state: 'preparing', seq: 0, done: 0, skipped: 0,
      remaining: (route.goals.length + Number(route.return_to_start)) * route.passes, legacy,
    };
  }

  private notify(state: State, reason?: string) {
    if (active !== this) return;
    this.status = { ...this.status, state, reason };
    broadcast(this.status);
  }

  private publish(action: 'start' | 'replace' | 'skip', route: Itinerary) {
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

  async handle(command: Exclude<RouteCommand, { action: 'start' | 'subscribe' }>) {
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
    let finalState: State = 'failed';
    let reason: string | undefined;
    try {
      await startMinimapNavigation({
        route: this.route,
        session: this.session,
        legacy: this.legacy,
        publish: async () => { if (!this.legacy) await this.publish('start', this.route); },
        accepted: () => {
          this.notify(this.legacy ? 'running' : 'accepted');
          if (!this.legacy) void this.poll();
        },
        finished: (state, error) => {
          finalState = state === 'succeeded' ? 'arrived' : state;
          reason = error;
        },
      });
      this.closing = true;
      if (!this.legacy && ['arrived', 'failed'].includes(finalState)) {
        const ack = await this.receipt();
        if (this.belongsToRoute(ack)) {
          this.status = ack;
          if (ack.state !== 'arrived' || ack.remaining !== 0 || !(ack.done > 0)) {
            finalState = 'failed';
            reason ||= ack.reason || 'StaleRequest';
          }
        } else {
          finalState = 'failed';
          reason ||= ack ? 'StaleRequest' : 'MissingReceipt';
        }
      }
    } catch (err) {
      reason = String(err);
      finalState = 'failed';
    } finally {
      this.closing = true;
      clearTimeout(this.timer);
      this.notify(finalState, reason);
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
  } else if (command.action === 'start') {
    if (active) {
      if (recent) broadcast(recent);
      toast.error('导航任务进行中，请修改剩余路线或先停止任务。');
      return;
    }
    active = new Run(command.route, !!command.legacy);
    void active.run();
  } else if (active) {
    void active.handle(command);
  }
}
