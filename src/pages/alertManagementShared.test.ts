import { describe, expect, it } from 'vitest';
import {
  alertRuleScopeSummary,
  buildEmptyRule,
  deliveryChannelLabel,
  deliveryErrorLabel,
  deliveryStatusLabel,
  normalizeAlertRuleNotificationChannels,
  parseAlertCompositeScope,
  parseAlertScopeDeviceIds,
  parseAlertScopeIpValues,
  serializeAlertCompositeScope,
  serializeAlertScopeDeviceIds,
  toggleAlertNotificationChannel,
} from './alertManagementShared';

describe('toggleAlertNotificationChannel', () => {
  it('drops legacy personal preference when an explicit channel is selected', () => { expect(toggleAlertNotificationChannel(['workspace'], 'email')).toEqual(['email']); });
  it('allows multiple explicit channels to be selected together', () => { expect(toggleAlertNotificationChannel(['email'], 'feishu')).toEqual(['email', 'feishu']); });
  it('allows clearing the last explicit channel so the form can require a choice', () => { expect(toggleAlertNotificationChannel(['email'], 'email')).toEqual([]); });
  it('does not reintroduce a personal preference channel', () => { expect(toggleAlertNotificationChannel(['email', 'feishu'], 'workspace')).toEqual(['email', 'feishu']); });
  it('keeps an empty selection empty until the user chooses a method', () => {
    expect(toggleAlertNotificationChannel([], 'email')).toEqual(['email']);
    expect(toggleAlertNotificationChannel(undefined, 'workspace')).toEqual([]);
  });
});

describe('normalizeAlertRuleNotificationChannels', () => {
  it('preserves workspace as follow-global default for network rules', () => {
    expect(normalizeAlertRuleNotificationChannels(['workspace'])).toEqual(['workspace']);
  });
  it('keeps supported methods and falls back to global default when only legacy channels exist', () => {
    expect(normalizeAlertRuleNotificationChannels(['email', 'dingtalk'])).toEqual(['email']);
    expect(normalizeAlertRuleNotificationChannels(['dingtalk'])).toEqual(['workspace']);
  });
  it('preserves the internal marker for host health thresholds', () => { expect(normalizeAlertRuleNotificationChannels(['workspace'], true)).toEqual(['workspace']); });
});

describe('alert rule scope helpers', () => {
  it('round-trips scheduled-job style composite asset filters', () => {
    const value = serializeAlertCompositeScope({ site: 'HQ', role: 'core', category: '', platform: 'cisco_ios', interface: 'Gi0/1' });
    expect(parseAlertCompositeScope(value)).toEqual({ site: 'HQ', role: 'core', category: '', platform: 'cisco_ios', interface: 'Gi0/1' });
  });
  it('splits selected IP scope values on commas, semicolons, and whitespace', () => {
    expect(parseAlertScopeIpValues('192.0.2.1, 192.0.2.2;\n192.0.2.1')).toEqual(['192.0.2.1', '192.0.2.2']);
  });
  it('round-trips confirmed CMDB device IDs without duplicates', () => {
    const value = serializeAlertScopeDeviceIds(['device-1', 'device-2', 'device-1']);
    expect(value).toBe('["device-1","device-2"]');
    expect(parseAlertScopeDeviceIds(value)).toEqual(['device-1', 'device-2']);
    expect(parseAlertScopeDeviceIds('{"device_ids":["device-1"]}')).toEqual([]);
  });
  it('summarizes confirmed execution machines by count', () => { expect(alertRuleScopeSummary('devices', '["device-1","device-2"]', 'exact', 'zh')).toBe('2 台执行机器'); });
  it('shows a concise readable summary instead of raw scope JSON', () => {
    expect(alertRuleScopeSummary('composite', '{"site":"HQ","role":"core","platform":"ios"}', 'contains', 'zh')) .toBe('站点: HQ · 角色: core · 平台: ios · 模糊');
  });
  it('creates new rules defaulting to follow-global notification channels', () => { expect(buildEmptyRule('admin').notification_channels).toEqual(['workspace']); });
});

describe('delivery label helpers', () => {
  it('localizes smtp/feishu channels, statuses, and unconfigured errors', () => {
    expect(deliveryChannelLabel('smtp', 'zh')).toBe('邮箱');
    expect(deliveryChannelLabel('feishu', 'zh')).toBe('飞书');
    expect(deliveryStatusLabel('succeeded', 'zh')).toBe('已送达');
    expect(deliveryStatusLabel('skipped', 'zh')).toBe('已跳过');
    expect(deliveryErrorLabel('feishu_unconfigured', 'zh')).toBe('未配置飞书通道');
  });
});

