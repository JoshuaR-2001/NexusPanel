import { describe, expect, it } from 'vitest';
import { appendCapped } from './terminal';

describe('appendCapped', () => {
  it('hängt an, solange die Grenze nicht erreicht ist', () => {
    expect(appendCapped('a\n', 'b\n', 5)).toBe('a\nb\n');
  });

  it('behält nur die letzten Zeilen', () => {
    expect(appendCapped('1\n2\n3\n', '4\n5\n', 3)).toBe('4\n5\n');
    expect(appendCapped('1\n2\n3', '\n4', 2)).toBe('3\n4');
  });
});
