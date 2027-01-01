import { describe, expect, it } from 'vitest';
import {
  evaluateFertilizerDeadline,
  formatClockMinutes,
  getFertilizerTiersWithDeadline,
  minutesUntilDeadline,
  parseClockMinutes,
  pickTierForDeadline,
} from '../src/catalog/fertilizer';

const at = (hours: number, minutes: number) => new Date(2026, 11, 30, hours, minutes, 0, 0);

describe('fertilizer deadline helpers', () => {
  it('parses and formats HH:MM clock values', () => {
    expect(parseClockMinutes('23:30')).toBe(1410);
    expect(parseClockMinutes('00:00')).toBe(0);
    expect(parseClockMinutes('24:00')).toBeNull();
    expect(parseClockMinutes('abc')).toBeNull();
    expect(formatClockMinutes(1410)).toBe('23:30');
    expect(formatClockMinutes(1440 + 90)).toBe('01:30');
    expect(formatClockMinutes(-30)).toBe('23:30');
  });

  it('measures time to the next occurrence of the deadline', () => {
    expect(minutesUntilDeadline(at(21, 0), '23:30')).toBe(150);
    expect(minutesUntilDeadline(at(21, 0), '00:00')).toBe(180);
    expect(minutesUntilDeadline(at(23, 50), '23:45')).toBe(1435);
    expect(minutesUntilDeadline(at(21, 0), 'invalid')).toBeNull();
  });

  it('respects an explicit day before and after midnight instead of rolling expired times forward', () => {
    const tomorrow = at(8, 0);
    tomorrow.setDate(tomorrow.getDate() + 1);
    expect(minutesUntilDeadline(at(7, 0), tomorrow)).toBe(1500);
    expect(minutesUntilDeadline(at(20, 0), at(8, 0))).toBe(0);
    expect(pickTierForDeadline(getFertilizerTiersWithDeadline(8, at(20, 0), at(8, 0)))).toBeNull();
    const midnight = new Date(tomorrow);
    midnight.setHours(0);
    expect(minutesUntilDeadline(midnight, tomorrow)).toBe(480);
    expect(evaluateFertilizerDeadline(midnight, tomorrow, 480)?.fits).toBe(true);
    expect(minutesUntilDeadline(tomorrow, tomorrow)).toBe(0);
  });

  it('marks fermentation that finishes before or after the deadline', () => {
    const fits = evaluateFertilizerDeadline(at(20, 0), '23:30', 160)!;
    expect(fits.fits).toBe(true);
    expect(fits.overMinutes).toBe(0);
    expect(fits.finishDay).toBe('today');
    expect(fits.finishClock).toBe('22:40');

    const late = evaluateFertilizerDeadline(at(21, 0), '23:30', 240)!;
    expect(late.fits).toBe(false);
    expect(late.overMinutes).toBe(90);
    expect(late.finishDay).toBe('tomorrow');
    expect(late.finishClock).toBe('01:00');
  });

  it('lists tiers with deadline status and picks the highest fitting tier', () => {
    const tiers = getFertilizerTiersWithDeadline(8, at(20, 0), '23:30').filter((tier) => tier.bags >= 10);
    expect(tiers.find((tier) => tier.bags === 10)?.status.fits).toBe(true);
    expect(tiers.find((tier) => tier.bags === 15)?.status.fits).toBe(false);
    expect(pickTierForDeadline(getFertilizerTiersWithDeadline(8, at(20, 0), '23:30'))?.bags).toBe(10);

    // 20:00 -> 04:00 gives 480 minutes, exactly enough for the 30-bag tier.
    expect(pickTierForDeadline(getFertilizerTiersWithDeadline(8, at(20, 0), '04:00'))?.bags).toBe(30);
    // 21:00 -> 23:30 gives 150 minutes; no >=10-bag tier can finish.
    expect(pickTierForDeadline(getFertilizerTiersWithDeadline(8, at(21, 0), '23:30'))).toBeNull();
  });
});
