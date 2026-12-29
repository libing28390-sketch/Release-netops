import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { SiteWorldMapView } from './SiteWorldMapView';
import type { SiteGeoInput } from '../siteGeoResolver';
import type { RackSummary } from '../types';

const makeSite = (id: string, name: string, city: string, province: string, lon: number, lat: number): SiteGeoInput => ({
  id,
  site_code: id.toUpperCase(),
  site_name: name,
  country: '中国',
  state_province: province,
  city,
  longitude: lon,
  latitude: lat,
});

const makeRack = (id: string, siteId: string, name: string): RackSummary =>
  ({
    id,
    name,
    site_id: siteId,
    total_u: 42,
    used_u: 10,
    device_count: 2,
    status: 'active',
  }) as unknown as RackSummary;

describe('SiteWorldMapView hover stability', () => {
  it('keeps Wuhan label position fixed and marks decorative rings pointer-events-none on hover', () => {
    const sites: SiteGeoInput[] = [
      makeSite('site-wuhan', '武汉核心机房', '武汉市', '湖北省', 114.3054, 30.5931),
      makeSite('site-ezhou', '鄂州节点', '鄂州市', '湖北省', 114.8949, 30.3919),
      makeSite('site-huanggang', '黄冈核心', '黄冈市', '湖北省', 114.8723, 30.4539),
      makeSite('site-nanchang', '南昌数据中心', '南昌市', '江西省', 115.8582, 28.6829),
    ];
    const racks: RackSummary[] = [
      makeRack('r-wh-1', 'site-wuhan', 'WH-R1'),
      makeRack('r-ez-1', 'site-ezhou', 'EZ-R1'),
      makeRack('r-ez-2', 'site-ezhou', 'EZ-R2'),
      makeRack('r-ez-3', 'site-ezhou', 'EZ-R3'),
      makeRack('r-hg-1', 'site-huanggang', 'HG-R1'),
      makeRack('r-hg-2', 'site-huanggang', 'HG-R2'),
      makeRack('r-hg-3', 'site-huanggang', 'HG-R3'),
      makeRack('r-hg-4', 'site-huanggang', 'HG-R4'),
      makeRack('r-nc-1', 'site-nanchang', 'NC-R1'),
      makeRack('r-nc-2', 'site-nanchang', 'NC-R2'),
    ];

    render(
      <SiteWorldMapView
        sites={sites}
        racks={racks}
        selectedSiteId="site-ezhou"
        zh
        onEnterSiteBuilding={vi.fn()}
        onEnterSiteOverview={vi.fn()}
      />,
    );

    const wuhanText = screen.getByText(/武汉\s*·/);
    const wuhanPillGroup = wuhanText.closest('g');
    expect(wuhanPillGroup).not.toBeNull();
    const initialTransform = wuhanPillGroup!.getAttribute('transform');
    expect(initialTransform).toBeTruthy();

    // Hovering Wuhan's pill must show the hover card without shifting the pill's transform.
    fireEvent.mouseEnter(wuhanPillGroup!);
    expect(screen.getByText('武汉核心机房')).toBeTruthy();
    expect(wuhanPillGroup!.getAttribute('transform')).toBe(initialTransform);

    // Decorative outer / hover / pulse rings inside the marker <g> must not intercept pointer events.
    const wuhanMarker = screen.getByRole('button', { name: /武汉/ });
    const circles = Array.from(wuhanMarker.querySelectorAll('circle'));
    expect(circles.length).toBeGreaterThanOrEqual(4);
    const interactiveCircles = circles.filter((c) => !c.classList.contains('pointer-events-none'));
    // Only the fixed transparent hit target and the core dot remain interactive.
    expect(interactiveCircles).toHaveLength(2);

    // Leaving restores normal state while keeping label position unchanged.
    fireEvent.mouseLeave(wuhanPillGroup!);
    expect(screen.queryByText('武汉核心机房')).toBeNull();
    expect(wuhanPillGroup!.getAttribute('transform')).toBe(initialTransform);
  });
});
