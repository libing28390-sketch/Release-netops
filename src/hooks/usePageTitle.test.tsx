import { describe, expect, it } from 'vitest';
import { renderHook } from '@testing-library/react';
import { usePageTitle } from './usePageTitle';

const getTitle = (language: 'zh' | 'en') => renderHook(() => usePageTitle({
  activeTab: 'tickets',
  automationPage: '',
  configPage: '',
  inventorySubPage: '',
  changeOrderPage: '',
  ipamPage: '',
  cmdbPage: '',
  language,
  t: (key) => key,
})).result.current;

describe('usePageTitle tickets route', () => {
  it('names the combined incident and service request workspace', () => {
    expect(getTitle('zh')).toBe('故障与服务工单');
    expect(getTitle('en')).toBe('Incidents & service requests');
  });
});

describe('usePageTitle IPAM discovery route', () => {
  it('uses a specific title for the discovered endpoints page', () => {
    const { result } = renderHook(() => usePageTitle({
      activeTab: 'ipam',
      automationPage: '',
      configPage: '',
      inventorySubPage: '',
      changeOrderPage: '',
      ipamPage: 'endpoints',
      cmdbPage: '',
      language: 'zh',
      t: (key) => key,
    }));
    expect(result.current).toBe('发现终端');
  });
});

describe('usePageTitle DCIM routes', () => {
  const resolveDcimTitle = (dcimPage: string, language: 'zh' | 'en', dcimSubView?: string) =>
    renderHook(() => usePageTitle({
      activeTab: 'dcim',
      automationPage: '',
      configPage: '',
      inventorySubPage: '',
      changeOrderPage: '',
      ipamPage: '',
      cmdbPage: '',
      dcimPage,
      dcimSubView,
      language,
      t: (key) => key,
    })).result.current;

  it('resolves localized titles for the 4 primary DCIM secondary workspaces', () => {
    expect(resolveDcimTitle('overview', 'zh')).toBe('资源总览');
    expect(resolveDcimTitle('overview', 'en')).toBe('DCIM Overview');
    expect(resolveDcimTitle('rooms', 'zh')).toBe('机房管理');
    expect(resolveDcimTitle('rooms', 'en')).toBe('Room Management');
    expect(resolveDcimTitle('racks', 'zh')).toBe('机柜管理');
    expect(resolveDcimTitle('racks', 'en')).toBe('Rack Management');
    expect(resolveDcimTitle('odf', 'zh')).toBe('光配管理');
    expect(resolveDcimTitle('odf', 'en')).toBe('ODF Management');
  });

  it('resolves specific titles for DCIM spatial sub-views and invalid paths', () => {
    expect(resolveDcimTitle('rooms', 'zh', 'room-layout')).toBe('2D 机房平面布局 · 机房管理');
    expect(resolveDcimTitle('rooms', 'zh', 'room-scene')).toBe('3D 机房孪生 · 机房管理');
    expect(resolveDcimTitle('racks', 'zh', 'rack-elevation')).toBe('2D 正反面板 · 机柜管理');
    expect(resolveDcimTitle('racks', 'en', 'rack-scene')).toBe('Single Rack 3D · Rack Management');
    expect(resolveDcimTitle('overview', 'zh', 'invalid')).toBe('无效路径 · 基础设施管理');
    expect(resolveDcimTitle('overview', 'en', 'invalid')).toBe('Invalid Route · DCIM');
  });
});
