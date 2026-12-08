import { uptime } from './format';
import { t as tl } from './i18n';
import type { SignInSource } from './machine';
import type { useFleet } from './fleet';

/** How long a sign-in has left, said the way W16 says it — `12 days` — and in
 *  the panel's own `2h 14m` once there are hours rather than days left, which
 *  is the point at which the hours are what you want to know. */
export function left(seconds: number | null): string {
  const days = seconds == null ? 0 : Math.floor(seconds / 86_400);
  return days ? (days === 1 ? tl('oneDay') : tl('nDays', { n: days })) : uptime(seconds);
}

/** What the screens need out of the fleet store to say anything here. Built
 *  from the slots so that `lib/machine.ts` never has to know there is a store. */
export function sources(hosts: ReturnType<typeof useFleet.getState>['hosts'],
                        order: string[]): SignInSource[] {
  return order.filter((k) => hosts[k]).map((k) => {
    const slot = hosts[k];
    return {
      hostKey: k,
      machine: slot.info?.name || slot.cfg.name || k,
      online: slot.status === 'online',
      accounts: slot.accounts,
      limits: slot.limits,
      versions: slot.info?.versions ?? null,
      chats: slot.chats,
    };
  });
}

/** Who besides that computer has a sign-in, in a few words; null when nobody
 *  does. All of the Mac's people (`people`, known to the admin only) is
 *  "everyone" rather than a roll call. */
export function sharedWith(names: string[] | undefined, people?: string[] | null): string | null {
  if (!names?.length) return null;
  if (people?.length && people.every((p) => names.includes(p))) return tl('accountSharedEveryone');
  return tl('accountSharedWith', { names: names.join(', ') });
}
