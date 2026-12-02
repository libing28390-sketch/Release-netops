import type { RackSummary } from './types';

export interface SiteGeoInput {
  id: string;
  site_code: string;
  site_name: string;
  country?: string | null;
  state_province?: string | null;
  city?: string | null;
  adcode?: string | null;
  district?: string | null;
  address?: string | null;
  timezone?: string | null;
  status?: string | null;
  latitude?: number | null;
  longitude?: number | null;
}

export type GeoPrecision = 'exact' | 'city' | 'province' | 'country' | 'timezone' | 'unmatched';

/**
 * Honest 5-state health status (MAP-009):
 * - critical: active fault / offline devices (highest priority; never masked by maintenance)
 * - warning: degraded / partial health
 * - normal: explicit monitoring evidence of healthy state
 * - maintenance: scheduled maintenance without active critical/warning faults
 * - unknown: empty racks/rooms or absence of monitoring evidence (NOT a fault)
 */
export type SiteHealthStatus = 'normal' | 'warning' | 'critical' | 'maintenance' | 'unknown';

export const HEALTH_SEVERITY_RANK: Readonly<Record<SiteHealthStatus, number>> = {
  critical: 4,
  warning: 3,
  normal: 2,
  maintenance: 1,
  unknown: 0,
};

export interface MapDataSourceMeta {
  id: string;
  name: string;
  file: string;
  source: string;
  coverage: string;
  license: string;
  reviewNumber: string | null;
  reviewVerificationStatus: 'pending_external_verification' | 'verified' | 'not_applicable';
  notes: string;
}

/**
 * MAP-004: Traceable map boundary data registry.
 */
export const MAP_DATA_REGISTRY: readonly MapDataSourceMeta[] = [
  {
    id: 'china-standard-full',
    name: 'China Administrative Boundaries (34 Provinces + South China Sea Nine-Dash Line)',
    file: 'src/pages/RackManagement/data/china-standard-full.json',
    source: 'DataV.GeoAtlas (100000_full.json)',
    coverage: 'China 34 provincial administrative divisions + 100000_JD South China Sea line',
    license:
      'DataV.GeoAtlas / AutoNavi public GeoJSON (commercial redistribution license and GS review compliance must be verified before external publication)',
    reviewNumber: 'GS(2024)0650',
    reviewVerificationStatus: 'pending_external_verification',
    notes:
      'GS(2024)0650 reference carried from upstream DataV.GeoAtlas metadata; verify official MNR map review number and license terms before public or commercial release.',
  },
  {
    id: 'world-countries-110m',
    name: 'World Countries 110m TopoJSON',
    file: 'world-atlas/countries-110m.json',
    source: 'Natural Earth 1:110m Cultural Vectors via world-atlas',
    coverage: 'Global countries (excluding ISO 156/158 which are sourced from china-standard-full.json)',
    license: 'ISC (world-atlas) / Public Domain (Natural Earth)',
    reviewNumber: null,
    reviewVerificationStatus: 'not_applicable',
    notes: 'Used for non-China landmasses and international borders in world overview.',
  },
] as const;

export interface ResolvedSiteGeo {
  site: SiteGeoInput;
  lon: number | null;
  lat: number | null;
  hasValidCoord: boolean;
  invalidExplicitCoord: boolean;
  precision: GeoPrecision;
  normalizedCityKey: string;
  cityLabel: string;
  regionLabel: string;
  fullAddress: string;
  rackCount: number;
  deviceCount: number;
  usedU: number;
  totalU: number;
  uUtilizationPct: number | null;
  ratedPowerW: number | null;
  measuredPowerW: number | null;
  /** Convenience numeric alias (measuredPowerW ?? 0) for legacy callers */
  powerW: number;
  offlineCount: number;
  healthStatus: SiteHealthStatus;
  alerting: boolean;
}

export interface SiteCityCluster {
  id: string;
  normalizedCityKey: string;
  cityLabel: string;
  regionLabel: string;
  lon: number;
  lat: number;
  sites: ResolvedSiteGeo[];
  rackCount: number;
  deviceCount: number;
  usedU: number;
  totalU: number;
  uUtilizationPct: number | null;
  ratedPowerW: number | null;
  measuredPowerW: number | null;
  /** Convenience numeric alias (measuredPowerW ?? 0) for legacy callers */
  powerW: number;
  offlineCount: number;
  healthStatus: SiteHealthStatus;
  alerting: boolean;
}

export interface PartitionedSitesGeo {
  located: ResolvedSiteGeo[];
  unlocated: ResolvedSiteGeo[];
  all: ResolvedSiteGeo[];
}

type Coord = [number, number]; // [lon, lat]

// Major Chinese cities + Global Data Center hubs (offline bilingual lookup)
const CITY_COORDS: Array<[string[], Coord]> = [
  // China Municipalities & SARs
  [['北京', 'beijing', 'peking'], [116.4074, 39.9042]],
  [['上海', 'shanghai'], [121.4737, 31.2304]],
  [['天津', 'tianjin'], [117.2009, 39.0842]],
  [['重庆', 'chongqing'], [106.5516, 29.563]],
  [['香港', 'hong kong', 'hongkong'], [114.1694, 22.3193]],
  [['澳门', 'macau', 'macao'], [113.5439, 22.1987]],
  [['台北', 'taipei'], [121.5654, 25.033]],
  // China Provincial Capitals & Tier-1/2 Tech/IDC Hubs
  [['武汉', 'wuhan'], [114.3054, 30.5931]],
  [['深圳', 'shenzhen'], [114.0579, 22.5431]],
  [['广州', 'guangzhou', 'canton'], [113.2644, 23.1291]],
  [['成都', 'chengdu'], [104.0665, 30.5723]],
  [['杭州', 'hangzhou'], [120.1551, 30.2741]],
  [['南京', 'nanjing'], [118.7969, 32.0603]],
  [['苏州', 'suzhou'], [120.5853, 31.2989]],
  [['西安', 'xian', "xi'an"], [108.9398, 34.3416]],
  [['长沙', 'changsha'], [112.9388, 28.2282]],
  [['郑州', 'zhengzhou'], [113.6254, 34.7466]],
  [['合肥', 'hefei'], [117.2272, 31.8206]],
  [['济南', 'jinan'], [117.12, 36.6512]],
  [['青岛', 'qingdao'], [120.3826, 36.0671]],
  [['宁波', 'ningbo'], [121.544, 29.8683]],
  [['无锡', 'wuxi'], [120.3119, 31.4912]],
  [['常州', 'changzhou'], [119.9741, 31.8112]],
  [['南通', 'nantong'], [120.8943, 31.9802]],
  [['福州', 'fuzhou'], [119.2965, 26.0745]],
  [['厦门', 'xiamen'], [118.0894, 24.4798]],
  [['泉州', 'quanzhou'], [118.6757, 24.8741]],
  [['东莞', 'dongguan'], [113.7518, 23.0207]],
  [['佛山', 'foshan'], [113.1214, 23.0215]],
  [['珠海', 'zhuhai'], [113.5767, 22.2707]],
  [['惠州', 'huizhou'], [114.4162, 23.1118]],
  [['韶关', 'shaoguan'], [113.5975, 24.8104]],
  [['沈阳', 'shenyang'], [123.4315, 41.8057]],
  [['大连', 'dalian'], [121.6147, 38.914]],
  [['长春', 'changchun'], [125.3235, 43.8171]],
  [['哈尔滨', 'harbin'], [126.5349, 45.8038]],
  [['石家庄', 'shijiazhuang'], [114.5149, 38.0428]],
  [['张家口', 'zhangjiakou'], [114.8875, 40.8244]],
  [['廊坊', 'langfang'], [116.6838, 39.538]],
  [['太原', 'taiyuan'], [112.5489, 37.8706]],
  [['大同', 'datong'], [113.3001, 40.0768]],
  [['呼和浩特', 'hohhot'], [111.7492, 40.8426]],
  [['乌兰察布', 'ulanchab', 'wulanchabu'], [113.1326, 40.9948]],
  [['南昌', 'nanchang'], [115.8582, 28.6829]],
  [['南宁', 'nanning'], [108.3665, 22.817]],
  [['海口', 'haikou'], [110.1983, 20.044]],
  [['三亚', 'sanya'], [109.5119, 18.2528]],
  [['昆明', 'kunming'], [102.8329, 24.8801]],
  [['贵阳', 'guiyang'], [106.6302, 26.6477]],
  [['贵安', 'guian'], [106.45, 26.42]],
  [['拉萨', 'lhasa'], [91.1409, 29.6456]],
  [['兰州', 'lanzhou'], [103.8343, 36.0611]],
  [['庆阳', 'qingyang'], [107.6436, 35.7098]],
  [['西宁', 'xining'], [101.7782, 36.6171]],
  [['银川', 'yinchuan'], [106.2309, 38.4872]],
  [['中卫', 'zhongwei'], [105.1968, 37.5002]],
  [['乌鲁木齐', 'urumqi'], [87.6168, 43.8256]],
  [['克拉玛依', 'karamay'], [84.8892, 45.5799]],
  [['芜湖', 'wuhu'], [118.4329, 31.3529]],
  [['宜昌', 'yichang'], [111.2865, 30.6919]],
  [['襄阳', 'xiangyang'], [112.1224, 32.0089]],
  [['温州', 'wenzhou'], [120.6994, 27.9943]],
  [['嘉兴', 'jiaxing'], [120.7555, 30.7461]],
  [['徐州', 'xuzhou'], [117.2841, 34.2058]],
  [['烟台', 'yantai'], [121.4479, 37.4638]],
  [['洛阳', 'luoyang'], [112.454, 34.6197]],
  [['绵阳', 'mianyang'], [104.6791, 31.4675]],
  [['高雄', 'kaohsiung'], [120.3014, 22.6273]],
  // Asia-Pacific Global Hubs
  [['东京', 'tokyo'], [139.6917, 35.6895]],
  [['大阪', 'osaka'], [135.5023, 34.6937]],
  [['首尔', 'seoul'], [126.978, 37.5665]],
  [['新加坡', 'singapore'], [103.8198, 1.3521]],
  [['吉隆坡', 'kuala lumpur'], [101.6869, 3.139]],
  [['曼谷', 'bangkok'], [100.5018, 13.7563]],
  [['雅加达', 'jakarta'], [106.8456, -6.2088]],
  [['马尼拉', 'manila'], [120.9842, 14.5995]],
  [['河内', 'hanoi'], [105.8542, 21.0285]],
  [['胡志明', 'ho chi minh'], [106.6297, 10.8231]],
  [['孟买', 'mumbai'], [72.8777, 19.076]],
  [['班加罗尔', 'bangalore', 'bengaluru'], [77.5946, 12.9716]],
  [['新德里', 'new delhi', 'delhi'], [77.209, 28.6139]],
  [['悉尼', 'sydney'], [151.2093, -33.8688]],
  [['墨尔本', 'melbourne'], [144.9631, -37.8136]],
  [['奥克兰', 'auckland'], [174.7633, -36.8485]],
  // Europe & Middle East Hubs
  [['法兰克福', 'frankfurt'], [8.6821, 50.1109]],
  [['伦敦', 'london'], [-0.1276, 51.5072]],
  [['阿姆斯特丹', 'amsterdam'], [4.9041, 52.3676]],
  [['巴黎', 'paris'], [2.3522, 48.8566]],
  [['都柏林', 'dublin'], [-6.2603, 53.3498]],
  [['苏黎世', 'zurich'], [8.5417, 47.3769]],
  [['慕尼黑', 'munich'], [11.582, 48.1351]],
  [['柏林', 'berlin'], [13.405, 52.52]],
  [['马德里', 'madrid'], [-3.7038, 40.4168]],
  [['米兰', 'milan'], [9.19, 45.4642]],
  [['斯德哥尔摩', 'stockholm'], [18.0686, 59.3293]],
  [['华沙', 'warsaw'], [21.0122, 52.2297]],
  [['莫斯科', 'moscow'], [37.6173, 55.7558]],
  [['迪拜', 'dubai'], [55.2708, 25.2048]],
  [['利雅得', 'riyadh'], [46.6753, 24.7136]],
  [['约翰内斯堡', 'johannesburg'], [28.0473, -26.2041]],
  // Americas Hubs
  [['阿什本', 'ashburn', 'northern virginia'], [-77.4875, 39.0438]],
  [['纽约', 'new york'], [-74.006, 40.7128]],
  [['硅谷', '圣何塞', 'san jose', 'santa clara', 'silicon valley'], [-121.8863, 37.3382]],
  [['旧金山', 'san francisco'], [-122.4194, 37.7749]],
  [['洛杉矶', 'los angeles'], [-118.2437, 34.0522]],
  [['西雅图', 'seattle'], [-122.3321, 47.6062]],
  [['达拉斯', 'dallas'], [-96.797, 32.7767]],
  [['芝加哥', 'chicago'], [-87.6298, 41.8781]],
  [['迈阿密', 'miami'], [-80.1918, 25.7617]],
  [['多伦多', 'toronto'], [-79.3832, 43.6532]],
  [['温哥华', 'vancouver'], [-123.1207, 49.2827]],
  [['圣保罗', 'sao paulo', 'são paulo'], [-46.6333, -23.5505]],
  [['墨西哥城', 'mexico city'], [-99.1332, 19.4326]],
];

const PROVINCE_COORDS: Array<[string[], Coord]> = [
  [['湖北', 'hubei'], [114.3054, 30.5931]],
  [['广东', 'guangdong'], [113.2644, 23.1291]],
  [['浙江', 'zhejiang'], [120.1551, 30.2741]],
  [['江苏', 'jiangsu'], [118.7969, 32.0603]],
  [['四川', 'sichuan'], [104.0665, 30.5723]],
  [['陕西', 'shaanxi'], [108.9398, 34.3416]],
  [['湖南', 'hunan'], [112.9388, 28.2282]],
  [['河南', 'henan'], [113.6254, 34.7466]],
  [['安徽', 'anhui'], [117.2272, 31.8206]],
  [['山东', 'shandong'], [117.12, 36.6512]],
  [['福建', 'fujian'], [119.2965, 26.0745]],
  [['河北', 'hebei'], [114.5149, 38.0428]],
  [['辽宁', 'liaoning'], [123.4315, 41.8057]],
  [['吉林', 'jilin'], [125.3235, 43.8171]],
  [['黑龙江', 'heilongjiang'], [126.5349, 45.8038]],
  [['山西', 'shanxi'], [112.5489, 37.8706]],
  [['内蒙古', 'inner mongolia'], [111.7492, 40.8426]],
  [['江西', 'jiangxi'], [115.8582, 28.6829]],
  [['广西', 'guangxi'], [108.3665, 22.817]],
  [['海南', 'hainan'], [110.1983, 20.044]],
  [['云南', 'yunnan'], [102.8329, 24.8801]],
  [['贵州', 'guizhou'], [106.6302, 26.6477]],
  [['西藏', 'tibet', 'xizang'], [91.1409, 29.6456]],
  [['甘肃', 'gansu'], [103.8343, 36.0611]],
  [['青海', 'qinghai'], [101.7782, 36.6171]],
  [['宁夏', 'ningxia'], [106.2309, 38.4872]],
  [['新疆', 'xinjiang'], [87.6168, 43.8256]],
  [['台湾', 'taiwan'], [121.5654, 25.033]],
  [['california', '加利福尼亚'], [-119.4179, 36.7783]],
  [['virginia', '弗吉尼亚'], [-78.6569, 37.4316]],
  [['texas', '德克萨斯'], [-99.9018, 31.9686]],
  [['new york', '纽约州'], [-74.006, 40.7128]],
];

const COUNTRY_COORDS: Array<[string[], Coord]> = [
  [['中国', 'china', 'cn', 'prc'], [104.1954, 35.8617]],
  [['美国', 'united states', 'usa', 'us'], [-98.5795, 39.8283]],
  [['日本', 'japan', 'jp'], [138.2529, 36.2048]],
  [['新加坡', 'singapore', 'sg'], [103.8198, 1.3521]],
  [['德国', 'germany', 'de'], [10.4515, 51.1657]],
  [['英国', 'united kingdom', 'uk', 'gb'], [-1.1743, 52.3555]],
  [['法国', 'france', 'fr'], [2.2137, 46.2276]],
  [['荷兰', 'netherlands', 'nl'], [5.2913, 52.1326]],
  [['韩国', 'south korea', 'korea', 'kr'], [127.7669, 35.9078]],
  [['澳大利亚', 'australia', 'au'], [133.7751, -25.2744]],
  [['加拿大', 'canada', 'ca'], [-106.3468, 56.1304]],
  [['印度', 'india', 'in'], [78.9629, 20.5937]],
  [['阿联酋', 'uae', 'united arab emirates', 'ae'], [53.8478, 23.4241]],
  [['巴西', 'brazil', 'br'], [-51.9253, -14.235]],
  [['俄罗斯', 'russia', 'ru'], [105.3188, 61.524]],
  [['马来西亚', 'malaysia', 'my'], [101.9758, 4.2105]],
  [['泰国', 'thailand', 'th'], [100.9925, 15.87]],
  [['印尼', '印度尼西亚', 'indonesia', 'id'], [113.9213, -0.7893]],
  [['越南', 'vietnam', 'vn'], [108.2772, 14.0583]],
  [['爱尔兰', 'ireland', 'ie'], [-8.2439, 53.4129]],
  [['瑞士', 'switzerland', 'ch'], [8.2275, 46.8182]],
];

const TIMEZONE_COORDS: Record<string, Coord> = {
  'asia/shanghai': [114.3, 31.2],
  'asia/chongqing': [106.55, 29.56],
  'asia/hong_kong': [114.17, 22.32],
  'asia/taipei': [121.57, 25.03],
  'asia/tokyo': [139.69, 35.69],
  'asia/seoul': [126.98, 37.57],
  'asia/singapore': [103.82, 1.35],
  'asia/kolkata': [77.21, 28.61],
  'asia/dubai': [55.27, 25.2],
  'europe/london': [-0.13, 51.51],
  'europe/berlin': [10.45, 51.17],
  'europe/paris': [2.35, 48.86],
  'europe/amsterdam': [4.9, 52.37],
  'america/new_york': [-74.01, 40.71],
  'america/chicago': [-87.63, 41.88],
  'america/los_angeles': [-118.24, 34.05],
  'australia/sydney': [151.21, -33.87],
};

export function normalizeGeoToken(raw?: string | null): string {
  return String(raw || '')
    .trim()
    .toLowerCase()
    .replace(/(省|市|自治区|特别行政区|壮族|回族|维吾尔|地区)$/g, '')
    .trim();
}

/**
 * MAP-004: Strict WGS84 coordinate validation.
 * Explicitly allows legal (0, 0) when both latitude and longitude are finite numbers.
 */
export function validateGeoCoordinates(
  lat: unknown,
  lon: unknown,
): { valid: true; lat: number; lon: number } | { valid: false } {
  if (typeof lat !== 'number' || typeof lon !== 'number') return { valid: false };
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return { valid: false };
  if (lat < -90 || lat > 90 || lon < -180 || lon > 180) return { valid: false };
  return { valid: true, lat, lon };
}

function buildLookupMap(entries: Array<[string[], Coord]>): Map<string, Coord> {
  const map = new Map<string, Coord>();
  for (const [keys, coord] of entries) {
    for (const k of keys) {
      map.set(k.toLowerCase(), coord);
    }
  }
  return map;
}

const CITY_MAP = buildLookupMap(CITY_COORDS);
const PROVINCE_MAP = buildLookupMap(PROVINCE_COORDS);
const COUNTRY_MAP = buildLookupMap(COUNTRY_COORDS);

function matchDictionary(raw: string | null | undefined, map: Map<string, Coord>): Coord | null {
  const norm = normalizeGeoToken(raw);
  if (!norm) return null;
  const direct = map.get(norm);
  if (direct) return direct;
  if (norm.length < 2) return null;
  for (const [key, coord] of map.entries()) {
    if (key.length >= 2 && (norm.includes(key) || key.includes(norm))) {
      return coord;
    }
  }
  return null;
}

/**
 * MAP-009: Aggregate 5-state health status by highest risk:
 * critical > warning > normal > maintenance > unknown.
 * Maintenance NEVER masks critical or warning.
 */
export function aggregateHealthStatus(statuses: readonly SiteHealthStatus[]): SiteHealthStatus {
  if (statuses.length === 0) return 'unknown';
  let best: SiteHealthStatus = 'unknown';
  let bestRank = HEALTH_SEVERITY_RANK.unknown;
  for (const st of statuses) {
    const rank = HEALTH_SEVERITY_RANK[st] ?? 0;
    if (rank > bestRank) {
      best = st;
      bestRank = rank;
    }
  }
  return best;
}

/**
 * MAP-009: Honest rack-level health derivation.
 * Empty racks/rooms are NOT faults; absence of active alerts without monitoring evidence
 * yields 'unknown' unless health_status === 'healthy' is explicitly present.
 */
export function deriveRackHealthStatus(rack: RackSummary): SiteHealthStatus {
  const st = String(rack.health_status || '').trim().toLowerCase();
  const lifecycle = String(rack.status || '').trim().toLowerCase();

  if (st === 'critical' || st === 'offline' || (rack.offline_device_count ?? 0) > 0) {
    return 'critical';
  }
  if (st === 'warning' || st === 'partial' || st === 'degraded') {
    return 'warning';
  }
  if (st === 'maintenance' || lifecycle === 'maintenance') {
    return 'maintenance';
  }
  if (st === 'healthy' || st === 'normal') {
    return 'normal';
  }
  return 'unknown';
}

export function deriveSiteHealthStatus(
  site: SiteGeoInput,
  siteRacks: readonly RackSummary[],
): SiteHealthStatus {
  const statuses: SiteHealthStatus[] = siteRacks.map((r) => deriveRackHealthStatus(r));
  const siteSt = String(site.status || '').trim().toLowerCase();
  if (siteSt === 'critical' || siteSt === 'offline') {
    statuses.push('critical');
  } else if (siteSt === 'warning' || siteSt === 'degraded') {
    statuses.push('warning');
  } else if (siteSt === 'maintenance') {
    statuses.push('maintenance');
  } else if (siteSt === 'healthy' || siteSt === 'normal') {
    statuses.push('normal');
  }
  return aggregateHealthStatus(statuses);
}

function deduplicateRacks(racks: readonly RackSummary[]): RackSummary[] {
  if (racks.length <= 1) return [...racks];
  const seen = new Set<string>();
  const unique: RackSummary[] = [];
  for (const r of racks) {
    if (r.id && seen.has(r.id)) continue;
    if (r.id) seen.add(r.id);
    unique.push(r);
  }
  return unique;
}

export function resolveSiteGeo(
  site: SiteGeoInput,
  siteRacks: RackSummary[] = [],
  zh = true,
): ResolvedSiteGeo {
  let lon: number | null = null;
  let lat: number | null = null;
  let precision: GeoPrecision = 'unmatched';
  let invalidExplicitCoord = false;

  const hasExplicitInput = site.latitude !== undefined && site.latitude !== null
    || site.longitude !== undefined && site.longitude !== null;

  const explicitCheck = validateGeoCoordinates(site.latitude, site.longitude);
  if (explicitCheck.valid) {
    lon = explicitCheck.lon;
    lat = explicitCheck.lat;
    precision = 'exact';
  } else {
    if (hasExplicitInput) {
      invalidExplicitCoord = true;
    }
    const cityHit =
      matchDictionary(site.city, CITY_MAP) ||
      matchDictionary(site.address, CITY_MAP) ||
      matchDictionary(site.site_name, CITY_MAP);
    if (cityHit) {
      [lon, lat] = cityHit;
      precision = 'city';
    } else {
      const provHit =
        matchDictionary(site.state_province, PROVINCE_MAP) ||
        matchDictionary(site.address, PROVINCE_MAP);
      if (provHit) {
        [lon, lat] = provHit;
        precision = 'province';
      } else {
        const countryHit = matchDictionary(site.country, COUNTRY_MAP);
        if (countryHit) {
          [lon, lat] = countryHit;
          precision = 'country';
        } else {
          const tzKey = String(site.timezone || '').trim().toLowerCase();
          if (tzKey && TIMEZONE_COORDS[tzKey]) {
            [lon, lat] = TIMEZONE_COORDS[tzKey];
            precision = 'timezone';
          }
        }
      }
    }
  }

  const hasValidCoord = lon !== null && lat !== null && precision !== 'unmatched';

  const rawCity =
    String(site.city || '').trim() ||
    String(site.state_province || '').trim() ||
    String(site.country || '').trim();
  const cityLabel = rawCity || (zh ? '未配置城市' : 'Unspecified City');

  const normalizedCityKey =
    String(site.adcode || '').trim().toLowerCase() ||
    normalizeGeoToken(site.city) ||
    normalizeGeoToken(site.state_province) ||
    normalizeGeoToken(site.country) ||
    (hasValidCoord && lon !== null && lat !== null ? `${lon.toFixed(2)},${lat.toFixed(2)}` : `unmatched:${site.id}`);

  const regionParts = [site.country, site.state_province, site.city]
    .map((p) => String(p || '').trim())
    .filter(Boolean);
  const regionLabel = regionParts.join(' · ');

  const addrParts = [site.district, site.address]
    .map((p) => String(p || '').trim())
    .filter(Boolean);
  const fullAddress = addrParts.join(' ') || regionLabel || (zh ? '未填写详细地址' : 'No address');

  const uniqueRacks = deduplicateRacks(siteRacks);
  const usedU = uniqueRacks.reduce((s, r) => s + (r.used_u || 0), 0);
  const totalU = uniqueRacks.reduce((s, r) => s + Math.max(0, r.total_u ?? 42), 0);
  const deviceCount = uniqueRacks.reduce((s, r) => s + (r.device_count || 0), 0);
  const offlineCount = uniqueRacks.reduce((s, r) => s + (r.offline_device_count || 0), 0);

  let ratedSum = 0;
  let hasRated = false;
  let measuredSum = 0;
  let hasMeasured = false;

  for (const r of uniqueRacks) {
    const capRaw =
      typeof r.power_capacity_watts === 'number'
        ? r.power_capacity_watts
        : typeof r.power_capacity_w === 'number'
          ? r.power_capacity_w
          : null;
    if (capRaw !== null && Number.isFinite(capRaw) && capRaw > 0) {
      ratedSum += capRaw;
      hasRated = true;
    }

    const usedRaw =
      typeof r.power_used_watts === 'number'
        ? r.power_used_watts
        : typeof r.current_power_w === 'number'
          ? r.current_power_w
          : null;
    if (
      usedRaw !== null &&
      Number.isFinite(usedRaw) &&
      (usedRaw > 0 || (usedRaw === 0 && (r.monitored_device_count ?? 0) > 0))
    ) {
      measuredSum += usedRaw;
      hasMeasured = true;
    }
  }

  const ratedPowerW = hasRated ? ratedSum : null;
  const measuredPowerW = hasMeasured ? measuredSum : null;
  const healthStatus = deriveSiteHealthStatus(site, uniqueRacks);
  const alerting = healthStatus === 'critical' || healthStatus === 'warning';

  return {
    site,
    lon,
    lat,
    hasValidCoord,
    invalidExplicitCoord,
    precision,
    normalizedCityKey,
    cityLabel,
    regionLabel,
    fullAddress,
    rackCount: uniqueRacks.length,
    deviceCount,
    usedU,
    totalU,
    uUtilizationPct: totalU > 0 ? Math.min(100, Math.round((usedU / totalU) * 100)) : null,
    ratedPowerW,
    measuredPowerW,
    powerW: measuredPowerW ?? 0,
    offlineCount,
    healthStatus,
    alerting,
  };
}

/**
 * Resolve & deduplicate sites by unique site ID and racks by unique rack ID,
 * cleanly separating located sites from unlocated sites (MAP-004).
 */
export function partitionResolvedSites(
  sites: readonly SiteGeoInput[],
  racks: readonly RackSummary[],
  zh = true,
): PartitionedSitesGeo {
  const uniqueRacks = deduplicateRacks(racks);
  const racksBySite = new Map<string, RackSummary[]>();
  for (const r of uniqueRacks) {
    if (!r.site_id) continue;
    const list = racksBySite.get(r.site_id);
    if (list) list.push(r);
    else racksBySite.set(r.site_id, [r]);
  }

  const seenSites = new Set<string>();
  const located: ResolvedSiteGeo[] = [];
  const unlocated: ResolvedSiteGeo[] = [];
  const all: ResolvedSiteGeo[] = [];

  for (const site of sites) {
    if (site.id && seenSites.has(site.id)) continue;
    if (site.id) seenSites.add(site.id);
    const resolved = resolveSiteGeo(site, racksBySite.get(site.id) || [], zh);
    all.push(resolved);
    if (resolved.hasValidCoord) {
      located.push(resolved);
    } else {
      unlocated.push(resolved);
    }
  }

  return { located, unlocated, all };
}

export function clusterSitesByCity(
  sites: SiteGeoInput[],
  racks: RackSummary[],
  zh = true,
): SiteCityCluster[] {
  const { located } = partitionResolvedSites(sites, racks, zh);

  const clusterMap = new Map<string, ResolvedSiteGeo[]>();
  for (const resolved of located) {
    if (resolved.lon === null || resolved.lat === null) continue;
    const key = resolved.normalizedCityKey;
    const list = clusterMap.get(key);
    if (list) list.push(resolved);
    else clusterMap.set(key, [resolved]);
  }

  const clusters: SiteCityCluster[] = [];
  for (const [key, items] of clusterMap.entries()) {
    items.sort(
      (a, b) =>
        b.rackCount - a.rackCount ||
        a.site.site_name.localeCompare(b.site.site_name, 'zh-CN') ||
        a.site.id.localeCompare(b.site.id),
    );
    const primary = items[0];
    const rackCount = items.reduce((s, x) => s + x.rackCount, 0);
    const deviceCount = items.reduce((s, x) => s + x.deviceCount, 0);
    const usedU = items.reduce((s, x) => s + x.usedU, 0);
    const totalU = items.reduce((s, x) => s + x.totalU, 0);
    const offlineCount = items.reduce((s, x) => s + x.offlineCount, 0);

    const ratedValues = items.map((x) => x.ratedPowerW).filter((v): v is number => v !== null);
    const measuredValues = items.map((x) => x.measuredPowerW).filter((v): v is number => v !== null);
    const ratedPowerW = ratedValues.length > 0 ? ratedValues.reduce((s, v) => s + v, 0) : null;
    const measuredPowerW = measuredValues.length > 0 ? measuredValues.reduce((s, v) => s + v, 0) : null;

    const healthStatus = aggregateHealthStatus(items.map((x) => x.healthStatus));
    const alerting = healthStatus === 'critical' || healthStatus === 'warning';

    clusters.push({
      id: `city-${key}`,
      normalizedCityKey: key,
      cityLabel: primary.cityLabel,
      regionLabel: primary.regionLabel,
      lon: primary.lon as number,
      lat: primary.lat as number,
      sites: items,
      rackCount,
      deviceCount,
      usedU,
      totalU,
      uUtilizationPct: totalU > 0 ? Math.min(100, Math.round((usedU / totalU) * 100)) : null,
      ratedPowerW,
      measuredPowerW,
      powerW: measuredPowerW ?? 0,
      offlineCount,
      healthStatus,
      alerting,
    });
  }

  clusters.sort(
    (a, b) =>
      b.rackCount - a.rackCount ||
      b.sites.length - a.sites.length ||
      a.id.localeCompare(b.id),
  );
  return clusters;
}
