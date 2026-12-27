import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { describe, expect, it } from 'vitest';
import catalog from './fruPreviewCatalog.json';

describe('FRU draft previews', () => {
  it('covers every draft without overriding an approved model', () => {
    const source = JSON.parse(readFileSync('assets/catalog/fru_catalog.json', 'utf8'));
    const drafts = source.frus.filter((item: { status: string }) => item.status === 'draft');
    expect(catalog.map(p => p.key).sort()).toEqual(drafts.map((p: { fru_key: string }) => p.fru_key).sort());
  });
  it('keeps each variant inside its reference slot and out of the live asset path', () => {
    for (const part of catalog) {
      expect(part.variants.length).toBeGreaterThan(0);
      for (const v of part.variants) {
        expect(v.file).toMatch(/^(glb|sizes\/\d+)\/fru_\w+\.glb$/);
        const bytes = readFileSync('public/assets/fru-preview/' + v.file);
        expect(createHash('sha256').update(bytes).digest('hex').slice(0, 12)).toBe(v.version);
        const gltf = JSON.parse(bytes.subarray(20, 20 + bytes.readUInt32LE(12)).toString());
        const meta = gltf.scenes[0].extras;
        expect(meta.assetKey).toBe(part.key);
        expect(meta.reviewStatus).toBe('draft');
        expect(meta.dimensionStatus).toBe('pending_verification');
        expect(meta.dimensionsM[0] * 1000).toBeLessThanOrEqual(v.mm[0]);
        expect(meta.dimensionsM[1] * 1000).toBeLessThanOrEqual(v.mm[1]);
        expect(v.hosts.length === 0).toBe(part.kind === 'sample');
      }
    }
  });
});
