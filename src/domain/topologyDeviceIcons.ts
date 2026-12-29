import { canonicalTopologyRole } from './topologyRoles';

export const TOPOLOGY_ICON_TYPES = [
  'switch', 'firewall', 'router', 'load_balancer', 'waf', 'vpn_gateway', 'server',
  'wireless_ap', 'wireless_controller', 'wireless', 'generic',
] as const;

export type TopologyIconType = typeof TOPOLOGY_ICON_TYPES[number];

const labels: Record<TopologyIconType, readonly [string, string]> = {
  switch: ['交换机', 'Switch'],
  firewall: ['防火墙', 'Firewall'],
  router: ['路由器', 'Router'],
  load_balancer: ['负载均衡', 'Load balancer'],
  waf: ['Web 应用防火墙', 'Web application firewall'],
  vpn_gateway: ['VPN 网关', 'VPN gateway'],
  server: ['服务器', 'Server'],
  wireless_ap: ['无线接入点', 'Wireless access point'],
  wireless_controller: ['无线控制器', 'Wireless controller'],
  wireless: ['其他无线设备', 'Other wireless device'],
  generic: ['通用设备', 'Generic device'],
};

export const topologyIconTypeLabel = (type: TopologyIconType, language = 'zh') => labels[type][language === 'zh' ? 0 : 1];

export type IconDevice = {
  hostname?: string;
  role?: string;
  role_identity?: string;
  device_category?: string;
  platform?: string;
  model?: string;
  vendor?: string;
};

const explicitTypes = new Set<string>(TOPOLOGY_ICON_TYPES.filter((type) => type !== 'generic'));
const switchRoles = new Set(['core', 'distribution', 'access', 'oob_switch']);
const wirelessCategories = new Set(['wireless', 'wireless_ap', 'wireless_controller']);

export const getTopologyDeviceIconType = (device: IconDevice): TopologyIconType => {
  const roles = [device.role_identity, device.role].map(canonicalTopologyRole);
  const specializedRole = roles.find((role) => explicitTypes.has(role) && role !== 'switch' && role !== 'wireless');
  if (specializedRole) return specializedRole as TopologyIconType;
  const hasWiredSwitchRole = roles.some((role) => switchRoles.has(role));
  const category = canonicalTopologyRole(device.device_category);
  if (explicitTypes.has(category) && !(hasWiredSwitchRole && wirelessCategories.has(category))) return category as TopologyIconType;
  if (category === '服务器') return 'server';
  if (roles.some((role) => role === 'switch' || switchRoles.has(role))) return 'switch';
  const fingerprint = [
    device.role_identity,
    device.role,
    device.device_category,
    device.vendor,
    device.platform,
    device.model,
    device.hostname,
  ]
    .map((value) => String(value || '').toLowerCase())
    .join(' ');
  if (/(waf|web application firewall|web防火墙)/.test(fingerprint)) return 'waf';
  if (/(load[-_ ]?balanc|\blb\b|f5|big[-_ ]?ip|adc\b|netscaler|citrix adc|haproxy|nginx plus)/.test(fingerprint)) return 'load_balancer';
  if (/(vpn|ipsec gateway|ssl vpn|远程接入网关)/.test(fingerprint)) return 'vpn_gateway';
  if (/(firewall|fortigate|forti|palo|pan-|checkpoint|srx|asa|ftd|usg|hillstone|sangfor\s*af|fw\b)/.test(fingerprint)) return 'firewall';
  if (/(wireless[_ -]?controller|无线控制器|\bwlc\b|\bac\d+\b)/.test(fingerprint)) return 'wireless_controller';
  if (/(wireless[_ -]?ap|access point|无线接入点|\bap\b|aironet)/.test(fingerprint)) return 'wireless_ap';
  if (/(wireless|wi-fi|wifi|aruba|unifi)/.test(fingerprint)) return 'wireless';
  if (/(router|gateway|wan|edge router|isr|asr|ne40|ne80|mx\b)/.test(fingerprint)) return 'router';
  if (/(switch|\bsw\d+|core|distribution|access|leaf|spine|nexus|catalyst|ce\d{4}|s57\d{2}|s67\d{2}|s77\d{2}|h3c\s*s\d|ruijie\s*rg-s)/.test(fingerprint)) return 'switch';
  if (/(server|compute|hypervisor|vmware|esxi|linux|windows server|unix)/.test(fingerprint)) return 'server';
  return 'generic';
};

const assets = import.meta.glob([
  '../assets/topology/devices/switches/switch.svg',
  '../assets/topology/devices/routers/router.svg',
  '../assets/topology/devices/firewalls/firewall.svg',
  '../assets/topology/devices/servers/server.svg',
  '../assets/topology/devices/wireless/wireless.svg',
], { eager: true, import: 'default', query: '?url' }) as Record<string, string>;

const assetCategories = {
  switch: 'switches', firewall: 'firewalls', router: 'routers', load_balancer: 'firewalls', waf: 'firewalls',
  vpn_gateway: 'firewalls', server: 'servers', wireless: 'wireless',
};

const preferredNames: Record<keyof typeof assetCategories, string[]> = {
  switch: ['switch.svg', 'cisco-switch-l3-480x480.svg', 'cisco-switch-l3-240x240.svg', 'cisco-switch-l3-144x144.svg'],
  router: ['router.svg'],
  firewall: ['firewall.svg'],
  load_balancer: ['load-balancer.svg', 'f5.svg', 'adc.svg', 'firewall.svg'],
  waf: ['waf.svg', 'web-application-firewall.svg', 'firewall.svg'],
  vpn_gateway: ['vpn-gateway.svg', 'vpn.svg', 'firewall.svg'],
  server: ['server.svg', 'server-linux.svg', 'server-windows.svg'],
  wireless: ['wireless.svg', 'access-point.svg', 'wifi-ap.svg'],
};

const builtinIcons = Object.fromEntries(Object.entries(assetCategories).map(([key, category]) => {
  const type = key as keyof typeof assetCategories;
  const matches = Object.entries(assets).filter(([path]) => path.includes(`/devices/${category}/`));
  const preferred = preferredNames[type].map((name) => matches.find(([path]) => path.endsWith(`/${name}`))?.[1]).find(Boolean);
  return [type, preferred || matches[0]?.[1]];
}));

const FALLBACK_ICON_SPEC: Record<TopologyIconType, { accent: string; badge: string; glyph: string }> = {
  switch: {
    accent: '#0369a1',
    badge: 'SW',
    glyph: '<path d="M16 24h26M36 19l6 5-6 5M42 34H16M22 29l-6 5 6 5" fill="none" stroke="#ffffff" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  router: {
    accent: '#c2410c',
    badge: 'RT',
    glyph: '<circle cx="29" cy="29" r="14" fill="none" stroke="#ffffff" stroke-width="2.4"/><path d="M29 18v22M18 29h22" stroke="#ffffff" stroke-width="2.4" stroke-linecap="round"/>',
  },
  firewall: {
    accent: '#b91c1c',
    badge: 'FW',
    glyph: '<path d="M16 22h26M16 29h26M16 36h26M24 22v7M34 22v7M29 29v7" fill="none" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round"/>',
  },
  load_balancer: {
    accent: '#7c3aed',
    badge: 'LB',
    glyph: '<path d="M16 29h10l12-9M26 29l12 9M38 20h4v4M38 38h4v-4" fill="none" stroke="#ffffff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  waf: {
    accent: '#be123c',
    badge: 'WAF',
    glyph: '<path d="M29 14l13 5v10c0 7-5 12-13 15-8-3-13-8-13-15V19z" fill="none" stroke="#ffffff" stroke-width="2.4" stroke-linejoin="round"/>',
  },
  vpn_gateway: {
    accent: '#0f766e',
    badge: 'VPN',
    glyph: '<rect x="19" y="27" width="20" height="13" rx="3" fill="none" stroke="#ffffff" stroke-width="2.4"/><path d="M23 27v-4a6 6 0 0 1 12 0v4" fill="none" stroke="#ffffff" stroke-width="2.4"/>',
  },
  server: {
    accent: '#15803d',
    badge: 'SRV',
    glyph: '<rect x="17" y="16" width="24" height="10" rx="2" fill="none" stroke="#ffffff" stroke-width="2.2"/><rect x="17" y="31" width="24" height="10" rx="2" fill="none" stroke="#ffffff" stroke-width="2.2"/><circle cx="22" cy="21" r="1.6" fill="#ffffff"/><circle cx="22" cy="36" r="1.6" fill="#ffffff"/>',
  },
  wireless_ap: {
    accent: '#6d28d9',
    badge: 'AP',
    glyph: '<path d="M18 25a15 15 0 0 1 22 0M22 30a10 10 0 0 1 14 0" fill="none" stroke="#ffffff" stroke-width="2.4" stroke-linecap="round"/><circle cx="29" cy="36" r="2.8" fill="#ffffff"/>',
  },
  wireless_controller: {
    accent: '#5b21b6',
    badge: 'AC',
    glyph: '<rect x="17" y="29" width="24" height="11" rx="2.5" fill="none" stroke="#ffffff" stroke-width="2.2"/><path d="M22 24a10 10 0 0 1 14 0M18 19a15 15 0 0 1 22 0" fill="none" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round"/>',
  },
  wireless: {
    accent: '#6d28d9',
    badge: 'WL',
    glyph: '<path d="M18 25a15 15 0 0 1 22 0M22 30a10 10 0 0 1 14 0" fill="none" stroke="#ffffff" stroke-width="2.4" stroke-linecap="round"/><circle cx="29" cy="36" r="2.8" fill="#ffffff"/>',
  },
  generic: {
    accent: '#475569',
    badge: 'DEV',
    glyph: '<rect x="18" y="18" width="22" height="22" rx="4" fill="none" stroke="#ffffff" stroke-width="2.4"/><circle cx="29" cy="29" r="3.5" fill="#ffffff"/>',
  },
};

const localFallbackIconCache = new Map<TopologyIconType, string>();

/**
 * Guaranteed local inline SVG data URI fallback (zero external network requests).
 */
export const getLocalFallbackTopologyIconUrl = (type: TopologyIconType): string => {
  const cached = localFallbackIconCache.get(type);
  if (cached) return cached;
  const spec = FALLBACK_ICON_SPEC[type] || FALLBACK_ICON_SPEC.generic;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 58 58" width="58" height="58"><rect x="4" y="4" width="50" height="50" rx="12" fill="${spec.accent}" stroke="#ffffff" stroke-width="2.5"/>${spec.glyph}</svg>`;
  const dataUrl = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  localFallbackIconCache.set(type, dataUrl);
  return dataUrl;
};

/**
 * Verify that an icon URL is strictly local/same-origin (never triggers external requests).
 */
export const isSafeLocalTopologyIconUrl = (url?: string | null): boolean => {
  const raw = String(url || '').trim();
  if (!raw) return false;
  if (/^data:image\/(?:svg\+xml|png)[;,]/i.test(raw)) return true;
  if (raw.startsWith('blob:')) return true;
  if (raw.startsWith('/') && !raw.startsWith('//')) return true;
  if (raw.startsWith('./') || raw.startsWith('../')) return true;
  if (/^(?:https?:|\/\/|javascript:|vbscript:)/i.test(raw)) {
    if (typeof window !== 'undefined' && window.location?.origin && /^https?:/i.test(raw)) {
      try {
        const parsed = new URL(raw);
        return parsed.origin === window.location.origin;
      } catch {
        return false;
      }
    }
    return false;
  }
  return false;
};

export const getBuiltInTopologyIconUrl = (type: TopologyIconType): string => {
  const mapped = type === 'wireless_ap' || type === 'wireless_controller' ? 'wireless' : type;
  return builtinIcons[mapped] || getLocalFallbackTopologyIconUrl(type);
};

export const getTopologyIconDimensions = (type: TopologyIconType) => {
  if (type === 'load_balancer') return { width: 52, height: 60 };
  if (type === 'firewall' || type === 'waf' || type === 'vpn_gateway') return { width: 50, height: 60 };
  return { width: 58, height: 58 };
};

export interface ResolvedTopologyDeviceIcon {
  type: TopologyIconType;
  primaryUrl: string;
  fallbackUrl: string;
  source: 'user' | 'builtin' | 'fallback';
  dimensions: { width: number; height: number };
}

/**
 * Resolve device icon URL with strict local-only safety and guaranteed local fallback.
 */
export const resolveTopologyDeviceIcon = (
  device: IconDevice,
  customIconUrl?: string | null,
): ResolvedTopologyDeviceIcon => {
  const type = getTopologyDeviceIconType(device);
  const dimensions = getTopologyIconDimensions(type);
  const localInline = getLocalFallbackTopologyIconUrl(type);
  const builtIn = getBuiltInTopologyIconUrl(type);
  if (isSafeLocalTopologyIconUrl(customIconUrl)) {
    return {
      type,
      primaryUrl: String(customIconUrl).trim(),
      fallbackUrl: builtIn || localInline,
      source: 'user',
      dimensions,
    };
  }
  const hasBuiltInAsset = builtIn !== localInline;
  return {
    type,
    primaryUrl: builtIn,
    fallbackUrl: localInline,
    source: hasBuiltInAsset ? 'builtin' : 'fallback',
    dimensions,
  };
};

/**
 * Deterministic error-fallback chain for SVG `<image>` load failures:
 * user icon -> built-in local SVG asset -> guaranteed inline local SVG data URI.
 */
export const resolveTopologyIconErrorFallback = (
  device: IconDevice,
  failedHref?: string | null,
): string => {
  const type = getTopologyDeviceIconType(device);
  const builtIn = getBuiltInTopologyIconUrl(type);
  const localInline = getLocalFallbackTopologyIconUrl(type);
  if (builtIn && builtIn !== failedHref) return builtIn;
  return localInline;
};
