import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Plus, Pencil, Trash2, RefreshCw, X, KeyRound, Building2, Network, Layers,
  Server, Search, Check, ShieldAlert, Eye, EyeOff, Copy,
  ChevronDown, ChevronUp, Download, Upload,
  FileSpreadsheet, Radio, ShieldCheck,
} from 'lucide-react';
import PageHero from '../components/PageHero';
import Pagination from '../components/Pagination';
import CmdbInterfaceCollectionProgress from '../components/CmdbInterfaceCollectionProgress';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { TableExportMenu } from '../components/ui/TableExportMenu';
import { PasswordInputField } from '../components/ui/PasswordInputField';
import { VirtualDataTable, type VirtualColumnDef } from '../components/ui/VirtualDataTable';
import { CrudModal } from '../components/ui/CrudModal';
import { SchemaForm, type FieldSpec } from '../components/ui/SchemaForm';
import { useIsMobile } from '../hooks/useIsMobile';
import { useJobPolling } from '../hooks/useJobPolling';
import { useCredentialSecretReveal } from '../hooks/useCredentialSecretReveal';
import { apiRequest, authHeaders as httpAuthHeaders } from '../api/http';
import { formatMacAddress } from '../utils/resourceFormatters';
import { fetchAllPaginatedItems } from '../utils/pagination';
import { isReservedSystemSite } from '../utils/siteIdentity';
import { buildCmdbExportData, buildCmdbVlanExportData } from './cmdbExport';
import { deviceRoleLabel } from '../domain/deviceLabels';
import { isCliCredentialType, shouldShowEnablePasswordField } from './credentialFormPolicy';

interface Props { language?: string; cmdbPage?: string; currentUser?: { role?: string }; }
type EntityKey = 'credentials' | 'devices' | 'interfaces' | 'sites' | 'vrfs' | 'vlans' | 'vlan-business';
type SiteContactField = 'contact_name' | 'contact_phone' | 'contact_email';
type CredentialSheetKey = 'ssh' | 'snmp';
type VlanDetailFields = { port_detail_rows: any[]; endpoint_details: any[]; meta?: Record<string, any> };
type SiteImportRow = Record<string, string>;
type SiteImportError = { row: number; message: string };
type CredentialImportRow = { sheet: CredentialSheetKey; sheetName: string; row: number; values: Record<string, string> };
type CredentialImportError = { sheet: string; row: number; message: string };
interface FieldDef {
  key: string; label: string; labelEn: string;
  type?: 'text' | 'number' | 'password' | 'select' | 'tel' | 'email';
  options?: { value: string; label: string; labelEn?: string }[];
  required?: boolean; placeholder?: string; maxLength?: number;
  inputMode?: React.HTMLAttributes<HTMLInputElement>['inputMode'];
  hideInTable?: boolean; hideInForm?: boolean; hideInCreate?: boolean; ciscoOnly?: boolean; secretFlag?: string;
}
interface PhoneRule { callingCode: string; minDigits: number; maxDigits: number; pattern?: RegExp }
interface GeoCountry { name: string; isoCode: string }
interface GeoState { name: string; isoCode: string; countryCode: string }
interface GeoCity { name: string; stateCode: string; countryCode: string }
interface GeoDistrict { name: string; displayName: string; pinyin: string; cityName: string; stateCode: string; countryCode: string }
interface GeoCatalog { countries: GeoCountry[]; states: GeoState[] }
interface GeoSelectOption { value: string; label: string; searchText?: string }
interface InterfaceMonitoringProfile { interface_role: string; utilization_warn_pct: number; utilization_high_pct: number; utilization_critical_pct: number; }
type InterfaceMonitoringProfileForm = Record<keyof InterfaceMonitoringProfile, string>;
type CredentialTemplateColumn = { key: string; label: string; labelEn: string; required: boolean; sample: string; note: string };
type CredentialSheetDefinition = { key: CredentialSheetKey; name: string; columns: readonly CredentialTemplateColumn[]; defaultType: string; allowedTypes: readonly string[]; };

const ENTITY_KEYS: readonly EntityKey[] = ['credentials', 'devices', 'interfaces', 'sites', 'vrfs', 'vlans', 'vlan-business'];
const VLAN_FORM_PAGE_SIZE = 100;
const VLAN_DETAIL_CACHE_LIMIT = 12;
const CREDENTIAL_POPOVER_LIMIT = 10;
const CREDENTIAL_DEVICES_PAGE_SIZE = 20;
const SITE_CONTACT_FIELDS: readonly SiteContactField[] = ['contact_name', 'contact_phone', 'contact_email'];
const CREDENTIAL_SECRET_FIELDS = new Set(['password', 'enable_password', 'snmp_community']);
const CHINA_LEGACY_COUNTRY_VALUES = new Set(['中国', 'China', 'CN', '台湾', 'Taiwan', 'TW', '香港', 'Hong Kong', 'HK', '澳门', 'Macau', 'MO']);
const INTERFACE_MONITORING_DEFAULTS = { utilization_warn_pct: 60, utilization_high_pct: 75, utilization_critical_pct: 90 } as const;

const INTERFACE_ROLE_OPTIONS = [
  { value: 'uplink', label: '上联', labelEn: 'Uplink' }, { value: 'wan', label: 'WAN', labelEn: 'WAN' },
  { value: 'transit', label: 'Transit', labelEn: 'Transit' }, { value: 'server', label: '服务器', labelEn: 'Server' },
  { value: 'storage', label: '存储', labelEn: 'Storage' }, { value: 'management', label: '管理', labelEn: 'Management' },
  { value: 'access', label: '接入', labelEn: 'Access' }, { value: 'loopback', label: 'Loopback', labelEn: 'Loopback' },
  { value: 'other', label: '其他', labelEn: 'Other' }, { value: 'unclassified', label: '未分类', labelEn: 'Unclassified' },
] as const;

const SITE_STATUS_OPTS = [
  { value: 'active', label: '在用', labelEn: 'Active' }, { value: 'planned', label: '规划中', labelEn: 'Planned' },
  { value: 'staging', label: '建设中', labelEn: 'Staging' }, { value: 'decommissioned', label: '已退役', labelEn: 'Decommissioned' },
  { value: 'offline', label: '离线', labelEn: 'Offline' },
];

const SITE_IMPORT_COLUMNS = [
  { key: 'site_name', header: '站点名称', headerEn: 'Site Name', required: true, sample: '北京生产中心' },
  { key: 'country', header: '国家', headerEn: 'Country', required: false, sample: '中国' },
  { key: 'state_province', header: '省份 / 州', headerEn: 'Province / State', required: false, sample: '北京市' },
  { key: 'city', header: '城市', headerEn: 'City', required: false, sample: '北京市' },
  { key: 'district', header: '区县', headerEn: 'District / County', required: false, sample: '朝阳区' },
  { key: 'contact_name', header: '联系人', headerEn: 'Contact', required: true, sample: '张三' },
  { key: 'contact_phone', header: '联系电话', headerEn: 'Contact Phone', required: true, sample: '+8613800000000' },
  { key: 'contact_email', header: '联系邮箱', headerEn: 'Contact Email', required: true, sample: 'ops@example.com' },
  { key: 'timezone', header: '时区', headerEn: 'Timezone', required: false, sample: 'Asia/Shanghai' },
  { key: 'address', header: '详细地址', headerEn: 'Address', required: false, sample: '示例路 1 号' },
  { key: 'status', header: '状态', headerEn: 'Status', required: false, sample: 'active' },
] as const;
const SITE_IMPORT_HEADER_ALIASES: Record<string, string> = Object.fromEntries(SITE_IMPORT_COLUMNS.flatMap(c => [[c.header, c.key], [c.headerEn, c.key], [c.key, c.key]]));

const SSH_CREDENTIAL_COLUMNS: readonly CredentialTemplateColumn[] = [
  { key: 'credential_name', label: '凭据名称', labelEn: 'Credential Name', required: true, sample: 'core-ssh-admin', note: '必须唯一；1-100 个字符' },
  { key: 'credential_type', label: '类型', labelEn: 'Credential Type', required: true, sample: 'ssh_password', note: 'ssh_password / ssh_key / api_token' },
  { key: 'username', label: '用户名', labelEn: 'Username', required: false, sample: 'admin', note: 'SSH 登录用户名' },
  { key: 'account_role', label: '账号角色', labelEn: 'Account Role', required: false, sample: 'normal', note: 'normal / admin / shared / unbound' },
  { key: 'password', label: '密码', labelEn: 'Password', required: false, sample: '', note: '导出时始终为空；导入时按需填写' },
  { key: 'enable_password', label: 'Enable 密码', labelEn: 'Enable Password', required: false, sample: '', note: '导出时始终为空；导入时按需填写' },
];
const SNMP_CREDENTIAL_COLUMNS: readonly CredentialTemplateColumn[] = [
  { key: 'credential_name', label: '凭据名称', labelEn: 'Credential Name', required: true, sample: 'core-snmp-monitor', note: '必须唯一；1-100 个字符' },
  { key: 'credential_type', label: '类型', labelEn: 'Credential Type', required: true, sample: 'snmpv2', note: 'snmpv2 / snmpv3' },
  { key: 'snmp_community', label: 'SNMP 团体字', labelEn: 'SNMP Community', required: false, sample: '', note: '导出时始终为空；snmpv2 必须填写' },
  { key: 'snmp_server', label: 'SNMP 服务器地址', labelEn: 'SNMP Server', required: false, sample: '', note: '可选；为空时使用设备管理 IP' },
];
const CREDENTIAL_SHEET_DEFS: readonly CredentialSheetDefinition[] = [
  { key: 'ssh', name: 'SSH', columns: SSH_CREDENTIAL_COLUMNS, defaultType: 'ssh_password', allowedTypes: ['ssh_password', 'ssh_key', 'api_token'] },
  { key: 'snmp', name: 'SNMP', columns: SNMP_CREDENTIAL_COLUMNS, defaultType: 'snmpv2', allowedTypes: ['snmpv2', 'snmpv3'] },
];
const CREDENTIAL_ROLE_VALUE_ALIASES: Record<string, string> = {
  normal: 'normal', admin: 'admin', shared: 'shared', unbound: 'unbound',
  普通账号: 'normal', 特权账号: 'admin', 通用账号: 'shared', 未指定: 'unbound',
  'Normal account': 'normal', 'Privileged account': 'admin', 'Shared account': 'shared', Unassigned: 'unbound',
};
const CRED_TYPE_OPTS = [
  { value: 'ssh_password', label: 'SSH 密码', labelEn: 'SSH Password' },
  { value: 'ssh_key', label: 'SSH 密钥', labelEn: 'SSH Key' },
  { value: 'snmpv2', label: 'SNMP v2c', labelEn: 'SNMP v2c' },
  { value: 'snmpv3', label: 'SNMP v3', labelEn: 'SNMP v3' },
  { value: 'api_token', label: 'API 令牌', labelEn: 'API Token' },
];
const VLAN_STATUS_OPTS = ['active', 'reserved', 'deprecated'].map(v => ({ value: v, label: v }));
const CRED_ROLE_OPTS = [
  { value: 'normal', label: '普通账号', labelEn: 'Normal account' }, { value: 'admin', label: '特权账号', labelEn: 'Privileged account' },
  { value: 'shared', label: '通用账号', labelEn: 'Shared account' },
  { value: 'unbound', label: '未指定', labelEn: 'Unassigned' },
];
const STATUS_STYLE_MAP: Record<string, string> = {
  active: 'bg-emerald-50 text-emerald-700 border-emerald-100 dark:bg-emerald-950/20 dark:text-emerald-400 dark:border-emerald-900/30',
  planned: 'bg-blue-50 text-blue-700 border-blue-100 dark:bg-blue-950/20 dark:text-blue-400 dark:border-blue-900/30',
  staging: 'bg-amber-50 text-amber-700 border-amber-100 dark:bg-amber-950/20 dark:text-amber-400 dark:border-amber-900/30',
  reserved: 'bg-amber-50 text-amber-700 border-amber-100 dark:bg-amber-950/20 dark:text-amber-400 dark:border-amber-900/30',
  offline: 'bg-rose-50 text-rose-700 border-rose-100 dark:bg-rose-950/20 dark:text-rose-400 dark:border-rose-900/30',
  default: 'bg-slate-50 text-slate-500 border-slate-200 dark:bg-slate-900/20 dark:text-slate-400 dark:border-slate-800',
};
const CRED_TYPE_LABELS: Record<string, [string, string]> = {
  ssh_password: ['SSH 密码', 'SSH Password'], ssh_key: ['SSH 私钥', 'SSH Key'],
  snmpv2: ['SNMP v2', 'SNMP v2'], snmpv3: ['SNMP v3', 'SNMP v3'], api_token: ['API 令牌', 'API Token'],
};
const ACCOUNT_ROLE_META: Record<string, { zh: string; en: string; cls: string }> = {
  normal: { zh: '普通账号', en: 'Normal', cls: 'bg-sky-50 text-sky-700 border-sky-100 dark:bg-sky-950/20 dark:text-sky-400 dark:border-sky-900/30' },
  admin: { zh: '特权账号', en: 'Privileged Account', cls: 'bg-rose-50 text-rose-700 border-rose-100 dark:bg-rose-950/20 dark:text-rose-400 dark:border-rose-900/30' },
  snmp: { zh: 'SNMP 采集', en: 'SNMP Collection', cls: 'bg-purple-50 text-purple-700 border-purple-100 dark:bg-purple-950/20 dark:text-purple-400 dark:border-purple-900/30' },
  mixed: { zh: '多角色', en: 'Mixed', cls: 'bg-amber-50 text-amber-700 border-amber-100 dark:bg-amber-950/20 dark:text-amber-400 dark:border-amber-900/30' },
  shared: { zh: '通用账号', en: 'Shared', cls: 'bg-violet-50 text-violet-700 border-violet-100 dark:bg-violet-950/20 dark:text-violet-400 dark:border-violet-900/30' },
  unbound: { zh: '未关联', en: 'Unbound', cls: 'bg-slate-50 text-slate-500 border-slate-200 dark:bg-slate-900/20 dark:text-slate-400 dark:border-slate-800' },
  login: { zh: '登录账号', en: 'Login', cls: 'bg-indigo-50 text-indigo-700 border-indigo-100 dark:bg-indigo-950/20 dark:text-indigo-400 dark:border-indigo-900/30' },
};
const COUNTRY_PHONE_RULES: Record<string, PhoneRule> = {
  CN: { callingCode: '86', minDigits: 11, maxDigits: 11, pattern: /1[3-9]\d{9}/ },
  US: { callingCode: '1', minDigits: 10, maxDigits: 10 }, CA: { callingCode: '1', minDigits: 10, maxDigits: 10 },
  GB: { callingCode: '44', minDigits: 10, maxDigits: 10 }, AU: { callingCode: '61', minDigits: 9, maxDigits: 9 },
  NZ: { callingCode: '64', minDigits: 8, maxDigits: 10 }, IN: { callingCode: '91', minDigits: 10, maxDigits: 10 },
  JP: { callingCode: '81', minDigits: 9, maxDigits: 10 }, KR: { callingCode: '82', minDigits: 9, maxDigits: 10 },
  SG: { callingCode: '65', minDigits: 8, maxDigits: 8 }, MY: { callingCode: '60', minDigits: 9, maxDigits: 10 },
  TH: { callingCode: '66', minDigits: 8, maxDigits: 9 }, VN: { callingCode: '84', minDigits: 9, maxDigits: 10 },
  DE: { callingCode: '49', minDigits: 7, maxDigits: 11 }, FR: { callingCode: '33', minDigits: 9, maxDigits: 9 },
  IT: { callingCode: '39', minDigits: 9, maxDigits: 10 }, ES: { callingCode: '34', minDigits: 9, maxDigits: 9 },
  RU: { callingCode: '7', minDigits: 10, maxDigits: 10 }, AE: { callingCode: '971', minDigits: 8, maxDigits: 9 },
  SA: { callingCode: '966', minDigits: 9, maxDigits: 9 }, BR: { callingCode: '55', minDigits: 10, maxDigits: 11 },
  MX: { callingCode: '52', minDigits: 10, maxDigits: 10 }, ZA: { callingCode: '27', minDigits: 9, maxDigits: 9 },
};
const COUNTRY_CALLING_CODES: Record<string, string> = {
  AF: '93', AL: '355', DZ: '213', AR: '54', AT: '43', BE: '32', BG: '359', BH: '973', BN: '673', BO: '591', BY: '375', CH: '41', CL: '56', CO: '57', CR: '506', CY: '357',
  CZ: '420', DK: '45', DO: '1', EC: '593', EG: '20', FI: '358', GR: '30', GT: '502', HK: '852', HR: '385', HU: '36', ID: '62', IE: '353', IL: '972', IR: '98', IQ: '964',
  IS: '354', JM: '1', JO: '962', KH: '855', KW: '965', KZ: '7', LA: '856', LB: '961', LK: '94', LU: '352', LV: '371', MC: '377', MM: '95', MN: '976', MO: '853', MT: '356',
  MV: '960', NG: '234', NL: '31', NO: '47', NP: '977', OM: '968', PA: '507', PE: '51', PH: '63', PK: '92', PL: '48', PT: '351', QA: '974', RO: '40', RS: '381', SE: '46',
  SK: '421', SI: '386', TR: '90', TW: '886', UA: '380', UY: '598', UZ: '998',
};
const CHINA_STATE_LABELS: Record<string, string> = {
  AH: '安徽省', BJ: '北京市', CQ: '重庆市', FJ: '福建省', GS: '甘肃省', GD: '广东省', GX: '广西壮族自治区', GZ: '贵州省', HI: '海南省', HE: '河北省', HL: '黑龙江省', HA: '河南省',
  HK: '香港特别行政区', HB: '湖北省', HN: '湖南省', IM: '内蒙古自治区', NM: '内蒙古自治区', JS: '江苏省', JX: '江西省', JL: '吉林省', LN: '辽宁省', MO: '澳门特别行政区',
  NX: '宁夏回族自治区', QH: '青海省', SN: '陕西省', SD: '山东省', SH: '上海市', SX: '山西省', SC: '四川省', TW: '台湾省', TJ: '天津市', XJ: '新疆维吾尔自治区', XZ: '西藏自治区', YN: '云南省', ZJ: '浙江省',
};
const COUNTRY_PINYIN_ALIASES: Record<string, string> = {
  CN: 'zhongguo', US: 'meiguo', JP: 'riben', KR: 'hanguo', GB: 'yingguo', SG: 'xinjiapo', MY: 'malaixiya', TH: 'taiguo', VN: 'yuenan', IN: 'yindu',
  RU: 'eluosi', DE: 'deguo', FR: 'faguo', IT: 'yidali', ES: 'xibanya', AU: 'aodaliya', CA: 'jianada', NZ: 'xinxilan', AE: 'alianqiutichang',
};
const CHINA_CITY_LABELS: Record<string, string> = {
  Beijing: '北京', Shanghai: '上海', Tianjin: '天津', Chongqing: '重庆', Guangzhou: '广州', Shenzhen: '深圳', Zhuhai: '珠海', Dongguan: '东莞', Foshan: '佛山', Hangzhou: '杭州',
  Ningbo: '宁波', Wenzhou: '温州', Nanjing: '南京', Suzhou: '苏州', Wuxi: '无锡', Xuzhou: '徐州', Wuhan: '武汉', Changsha: '长沙', Zhengzhou: '郑州', Jinan: '济南',
  Qingdao: '青岛', Shenyang: '沈阳', Dalian: '大连', Harbin: '哈尔滨', Changchun: '长春', XiAn: '西安', Xian: '西安', Chengdu: '成都', Kunming: '昆明', Guiyang: '贵阳',
  Nanning: '南宁', Haikou: '海口', Fuzhou: '福州', Xiamen: '厦门', Hefei: '合肥', Nanchang: '南昌', Taiyuan: '太原', Shijiazhuang: '石家庄', Hohhot: '呼和浩特', Urumqi: '乌鲁木齐',
  Lanzhou: '兰州', Xining: '西宁', Yinchuan: '银川', Lhasa: '拉萨', Hainan: '海南', HongKong: '香港', Macau: '澳门', Taipei: '台北', Kaohsiung: '高雄', Taichung: '台中', Tainan: '台南',
  Anlu: '安陆', Buhe: '布河', Caidian: '蔡甸', Caohe: '漕河', Chengzhong: '城中', Danjiangkou: '丹江口', Daye: '大冶', Duobao: '多宝', Enshi: '恩施',
  EnshiTujiazuMiaozuZizhizhou: '恩施土家族苗族自治州', Ezhou: '鄂州', EzhouShi: '鄂州', Fengkou: '丰口', Guangshui: '广水', GuchengChengguanzhen: '谷城', Hanchuan: '汉川',
  Huanggang: '黄冈', Huangmei: '黄梅', Huangpi: '黄陂', Huangshi: '黄石', Huangzhou: '黄州', Jingling: '竟陵', Jingmen: '荆门', JingmenShi: '荆门', Jingzhou: '荆州',
  Laohekou: '老河口', Lichuan: '利川', Macheng: '麻城', NanzhangChengguanzhen: '南漳', Puqi: '赤壁', Qianjiang: '潜江', Shashi: '沙市', Shennongjia: '神农架',
  Shiyan: '十堰', Suizhou: '随州', Wuxue: '武穴', Xiangyang: '襄阳', Xianning: '咸宁', XianningPrefecture: '咸宁', Xiantao: '仙桃', Xiaogan: '孝感', Xihe: '溪河',
  Xindi: '新堤', Xinshi: '新市', Xinzhou: '新洲', Xiulin: '秀林', Yichang: '宜昌', Yicheng: '宜城', YunmengChengguanzhen: '云梦', Zaoyang: '枣阳', Zhicheng: '枝城', Zhijiang: '枝江', Zhongxiang: '钟祥',
};
const CHINA_CITY_BY_STATE_PACKED: Record<string, string> = {
  AH: 'anqing=安庆市|anqingshi=安庆市|bengbu=蚌埠市|bozhou=亳州市|chaohu=巢湖市|chizhou=池州市|chizhoushi=池州市|chuzhou=滁州市|chuzhoushi=滁州市|datong=大通区|fuyang=阜阳市|fuyangshi=阜阳市|gushu=姑孰镇|hefei=合肥市|hefeishi=合肥市|huaibei=淮北市|huainan=淮南市|huainanshi=淮南市|huangshan=黄山市|huangshanshi=黄山市|jieshou=界首市|lu\u2019an=六安市|lucheng=庐城镇|mingguang=明光市|suixi=濉溪县|suzhou=宿州市|suzhoushi=宿州市|tangzhai=唐寨镇|wucheng=无城镇|wuhu=芜湖市|wusong=五松镇|xuanzhou=宣州区',
  BJ: 'changping=昌平区|daxing=大兴区|fangshan=房山区|mentougou=门头沟区|shunyi=顺义区|tongzhou=通州区',
  CQ: 'beibei=北碚区|caijia=蔡家镇|dongxi=东溪镇|fuling=涪陵区|ganshui=赶水镇|hechuan=合川区|jijiang=几江街道|yongchuan=永川区|yudong=鱼洞街道|wanxian=万州区',
  FJ: 'chengmen=城门镇|chixi=赤溪镇|dadeng=大嶝街道|daixi=代溪镇|danyang=丹阳镇|daqiao=大桥镇|dongdai=东岱镇|donghu=东湖镇|dongling=东岭镇|dongyuan=东园镇|feiluan=飞鸾镇|fengzhou=丰州镇|fu\u2019an=福安市|fuding=福鼎市|fuqing=福清市|fuzhou=福州市|gantang=甘棠镇|guantou=琯头镇|gufeng=古峰镇|hetang=鹤塘镇|hongtang=洪塘镇|huangtian=黄田镇|huotong=霍童镇|jian\u2019ou=建瓯市|jiangkou=江口镇|jianjiang=鉴江镇|jingfeng=净峰镇|jinjiang=晋江市|jinjing=金井镇|kengyuan=坑园镇|longmen=龙门镇|longyan=龙岩市|luoyang=螺阳镇|luxia=炉下镇|maping=马坪镇|min\u2019an=民安街道|nanping=南平市|neikeng=内坑镇|ningde=宁德市|pandu=潘渡镇|pucheng=浦城县|putian=莆田市|qibu=起步镇|quanzhou=泉州市|sanming=三明市|shajiang=沙江镇|shangjie=上街镇|shanxia=山霞镇|shanyang=杉洋镇|shaowu=邵武市|shijing=石井镇|shima=石码街道|shuangxi=双溪街道|shuikou=水口镇|tangkou=棠口镇|tantou=潭头镇|tingjiang=亭江镇|tuzhai=涂寨镇|wuyishan=武夷山市|xiahu=下浒镇|xiamen=厦门市|xiancun=咸村镇|xiangyun=翔云镇|xibing=溪柄镇|ximei=溪美街道|xinan=溪南镇|xindian=新店镇|yanghou=洋后镇|yangzhong=洋中街道|yinglin=英林镇|yongning=永宁镇|yushan=玉山镇|zhangwan=漳湾镇|zhangzhou=漳州市|zhongfang=中房镇',
  GD: 'anbu=庵埠镇|chaozhou=潮州市|chenghua=澄华街道|daliang=大良街道|danshui=淡水街道|dasha=大沙街道|dongguan=东莞市|donghai=东海街道|ducheng=都城镇|encheng=恩城街道|foshan=佛山市|foshanshi=佛山市|gaoyao=高要区|gaozhou=高州市|guangzhou=广州市|guangzhoushi=广州市|haimen=海门镇|hepo=河婆街道|heyuan=河源市|huaicheng=怀城街道|huanggang=黄冈镇|huazhou=化州市|huicheng=惠城区|huizhou=惠州市|humen=虎门镇|jiangmen=江门市|jiazi=甲子镇|jieyang=揭阳市|lecheng=乐城街道|lianjiang=廉江市|lianzhou=连州市|licheng=荔城街道|lubu=禄步镇|luocheng=罗城街道|luoyang=洛阳镇|maba=马坝镇|maoming=茂名市|meizhou=梅州市|nanfeng=南丰镇|pingshan=坪山区|puning=普宁市|qingyuan=清远市|sanshui=三水区|shantou=汕头市|shanwei=汕尾市|shaoguan=韶关市|shaping=沙坪镇|shilong=石龙镇|shiqiao=市桥街道|shiwan=石湾街道|shixing=始兴县|taishan=台山市|tangping=塘坪镇|wuchuan=吴川市|xingning=兴宁市|xinhui=新会区|xinyi=信宜市|xiongzhou=雄州街道|xucheng=徐城街道|yangchun=阳春市|yangjiang=阳江市|yingcheng=英城街道|yunfu=云浮市|zhanjiang=湛江市|zhaoqing=肇庆市|zhongshan=中山市|zhuhai=珠海市',
  GS: 'baiyin=白银市|dingxishi=定西市|hezuo=合作市|jiayuguan=嘉峪关市|jinchang=金昌市|jiuquan=酒泉市|lanzhou=兰州市|laojunmiao=老君庙镇|linxiahuizuzizhizhou=临夏回族自治州|longnanshi=陇南市|mawu=马坞镇|pingliang=平凉市|qingyangshi=庆阳市|tianshui=天水市|wuwei=武威市|zhangye=张掖市|zhangyeshi=张掖市',
  GX: 'babu=八步区|baihe=百合镇|baiseshi=百色市|beihai=北海市|chongzuoshi=崇左市|fangchenggangshi=防城港市|guigang=贵港市|guilin=桂林市|guilinshi=桂林市|guiping=桂平市|hechishi=河池市|jinji=金鸡镇|laibin=来宾市|lianzhou=廉州镇|lingcheng=灵城街道|liuzhoushi=柳州市|luorong=雒容镇|nandu=南渡镇|nanning=南宁市|pingnan=平南县|pumiao=蒲庙镇|qinzhou=钦州市|wuzhou=梧州市|yangshuo=阳朔县|yashan=亚山镇|yulin=玉林市',
  GZ: 'anshun=安顺市|bahuang=坝黄镇|bangdong=邦洞街道|benchu=坌处镇|bijie=毕节市|chadian=茶店街道|changsha=长沙镇|chumi=楚米镇|dabachang=大坝场镇|gaoniang=高酿镇|guandu=官渡镇|guiyang=贵阳市|hongzhou=洪州镇|huaqiu=花秋镇|lantian=蓝田镇|liupanshui=六盘水市|loushanguan=娄山关街道|maoping=茅坪镇|pingjiang=平江镇|sanchahe=三岔河镇|sangmu=桑木镇|shiqian=石阡县|songkan=松坎镇|tingdong=停洞镇|tonggu=铜鼓镇|tongren=铜仁市|wenshui=温水镇|xiajiang=下江镇|xiaoweizhai=小围寨街道|xinzhan=新站镇|xishan=西山镇|xujiaba=许家坝镇|yangtou=漾头镇|zhongchao=中潮镇|zhujiachang=朱家场镇|zunyi=遵义市|duyun=都匀市|weining=威宁县',
  HA: 'anyang=安阳市|anyangshi=安阳市|binhe=滨河街道|chengguan=城关镇|dingcheng=定城街道|hancheng=韩城镇|hebi=鹤壁市|huazhou=花洲街道|huichang=会昌街道|jianshe=建设街道|jiaozuo=焦作市|jishui=汲水镇|jiyuan=济源市|kaifeng=开封市|kaiyuan=开元街道|luoyang=洛阳市|minggang=明港街道|nanyang=南阳市|pingdingshan=平顶山市|puyangshi=濮阳市|qingping=清平街道|runing=汝宁街道|ruzhou=汝州市|shangqiu=商丘市|songyang=嵩阳街道|suohe=索河街道|wacheng=娲城街道|xincheng=新城街道|xinhualu=新华路街道|xinxiang=新乡市|xinxiangshi=新乡市|xinyang=信阳市|xixiang=西向镇|xuchang=许昌市|xuchangshi=许昌市|yakou=垭口街道|yigou=宜沟镇|yima=义马市|yingchuan=颍川街道|yunyang=云阳镇|zhengzhou=郑州市|zhoukou=周口市|zhumadian=驻马店市|zhumadianshi=驻马店市|zijinglu=紫荆路街道',
  HB: 'anlu=安陆市|buhe=埠河镇|caidian=蔡甸区|caohe=漕河镇|chengzhong=城中街道|danjiangkou=丹江口市|daye=大冶市|duobao=多宝镇|enshitujiazumiaozuzizhizhou=恩施土家族苗族自治州|ezhou=鄂州市|ezhoushi=鄂州市|fengkou=峰口镇|guangshui=广水市|hanchuan=汉川市|huanggang=黄冈市|huangmei=黄梅县|huangpi=黄陂区|huangzhou=黄州区|jingling=竟陵街道|jingmen=荆门市|jingmenshi=荆门市|jingzhou=荆州市|laohekou=老河口市|lichuan=利川市|macheng=麻城市|qianjiang=潜江市|qingquan=清泉镇|shiyan=十堰市|suizhou=随州市|wuhan=武汉市|wuxue=武穴市|xiangyang=襄阳市|xianning=咸宁市|xiantao=仙桃市|xiaogan=孝感市|xihe=西河镇|xindi=新堤街道|xinzhou=新洲区|xiulin=绣林街道|yichang=宜昌市|yicheng=宜城市|zaoyang=枣阳市|zhicheng=枝城镇|zhijiang=枝江市|zhongxiang=钟祥市',
  HE: 'baoding=保定市|cangzhou=沧州市|cangzhoushi=沧州市|changli=昌黎县|chengde=承德市|dingzhou=定州市|fengrun=丰润区|guye=古冶区|handan=邯郸市|hecun=和村镇|hengshui=衡水市|langfang=廊坊市|langfangshi=廊坊市|linshui=临水镇|linxi=临西县|luancheng=栾城区|nangong=南宫市|pengcheng=彭城镇|qinhuangdao=秦皇岛市|renqiu=任丘市|shahecheng=沙河城镇|shanhaiguan=山海关区|shijiazhuang=石家庄市|shijiazhuangshi=石家庄市|songling=松岭镇|tangjiazhuang=唐家庄街道|tangshan=唐山市|tangshanshi=唐山市|xingtai=邢台市|xinji=辛集市|zhangjiakou=张家口市|zhangjiakoushi=张家口市|zhaogezhuang=赵各庄街道|zunhua=遵化市',
  HI: 'basuo=八所镇|haikou=海口市|jinjiang=金江镇|lincheng=临城镇|nada=那大镇|qionghai=琼海市|qiongshan=琼山区|sansha=三沙市|sanya=三亚市|wanning=万宁市|wenchang=文昌市|xiuying=秀英区',
  HL: 'acheng=阿城区|anda=安达市|baiquan=拜泉县|bamiantong=八面通镇|baoqing=宝清县|baoshan=宝山区|bayan=巴彦县|bei\u2019an=北安市|binzhou=宾州镇|boli=勃利县|chaihe=柴河镇|chengzihe=城子河区|daqing=大庆市|dongning=东宁市|dongxing=东兴镇|fendou=奋斗街道|fengxiang=凤翔镇|fujin=富锦市|fuli=富力街道|fuyu=富裕县|fuyuan=抚远市|gannan=甘南县|hailin=海林市|hailun=海伦市|hegang=鹤岗市|heihe=黑河市|honggang=红岗区|huanan=桦南县|hulan=呼兰区|jiamusi=佳木斯市|jidong=鸡东县|jixi=鸡西市|langxiang=朗乡镇|lanxi=兰西县|lingdong=岭东区|linkou=林口县|longfeng=龙凤区|longjiang=龙江县|mingshui=明水县|mishan=密山市|mudanjiang=牡丹江市|nehe=讷河市|nenjiang=嫩江市|nianzishan=碾子山区|ning\u2019an=宁安市|qinggang=青冈县|shangzhi=尚志市|shuangcheng=双城区|shuangyashan=双鸭山市|suifenhe=绥芬河市|suihua=绥化市|suileng=绥棱县|tahe=塔河县|tailai=泰来县|tieli=铁力市|wangkui=望奎县|wuchang=五常市|xinqing=新青镇|yichun=伊春市|yilan=依兰县|youhao=友好区|zhaodong=肇东市|zhaoyuan=肇源县|zhaozhou=肇州县|qiqihar=齐齐哈尔市',
  HN: 'anjiang=安江镇|anping=安平镇|anxiang=安乡县|baisha=白沙镇|biyong=碧涌镇|boyang=播阳镇|bozhou=波洲镇|changde=常德市|changsha=长沙市|changshashi=长沙市|chatian=茶田镇|chenzhou=郴州市|dengjiapu=邓家铺镇|dengyuantai=邓元泰镇|dongshandongzuxiang=东山侗族乡|fenghuang=凤凰县|gaoqiao=高桥街道|guankou=关口街道|hengbanqiao=横板桥镇|hengyang=衡阳市|hexiangqiao=荷香桥镇|hongjiang=洪江市|hongqiao=洪桥街道|huaihua=怀化市|huanglong=黄龙镇|huangmaoyuan=黄茅园镇|huangqiao=黄桥镇|huangtukuang=黄土矿镇|huangxikou=黄溪口镇|huaqiao=花桥镇|huayuan=花垣县|huomachong=火马冲镇|jiangkouxu=江口墟镇|jinhe=锦和镇|jinshiqiao=金石桥镇|lanli=兰里镇|leiyang=耒阳市|lengshuijiang=冷水江市|lengshuitan=冷水滩区|liangyaping=两丫坪镇|lianyuan=涟源市|lixiqiao=李熙桥镇|longtan=龙潭镇|loudi=娄底市|luojiu=罗旧镇|luyang=卢阳镇|ma\u2019an=马鞍镇|maoping=茅坪镇|nanmuping=楠木坪镇|nanzhou=南洲镇|pukou=浦口镇|qiancheng=黔城镇|qianzhou=乾州街道|qiaojiang=桥江镇|qingxi=清溪镇|qionghu=琼湖街道|ruoshui=若水镇|shangmei=上梅街道|shanmen=山门镇|shijiang=石江镇|shuangjiang=双江镇|shuiche=水车镇|simenqian=司门前镇|tangjiafang=唐家坊镇|tanwan=潭湾镇|tongwan=铜湾镇|tuokou=托口镇|wantouqiao=湾头桥镇|wenxing=文星街道|wulingyuan=武陵源区|wuxi=浯溪街道|wuyang=武阳镇|xiangtan=湘潭市|xiangxitujiazumiaozuzizhizhou=湘西土家族苗族自治州|xiangxiang=湘乡市|xianxi=仙溪镇|xiaoshajiang=小沙江镇|xixi=洗溪镇|xiyan=西岩镇|yanmen=岩门镇|yiyang=益阳市|yongfeng=永丰街道|yongzhou=永州市|yueyang=岳阳市|yueyangshi=岳阳市|yutan=玉潭街道|zhaishimiaozudongzuxiang=寨市苗族侗族乡|zhangjiajie=张家界市|zhongfang=中方县|zhongzhai=中寨镇|zhuzhou=株洲市|zhuzhoushi=株洲市',
  JL: 'baicheng=白城市|baishan=白山市|baishishan=白石山镇|changchun=长春市|chaoyang=朝阳区|dashitou=大石头镇|dehui=德惠市|dongfeng=东丰县|dunhua=敦化市|erdaojiang=二道江区|fuyu=扶余市|gongzhuling=公主岭市|guangming=光明街道|helong=和龙市|huadian=桦甸市|huangnihe=黄泥河镇|huinan=辉南县|ji\u2019an=集安市|jilin=吉林市|jishu=吉舒街道|jiutai=九台区|kaitong=开通镇|liaoyuan=辽源市|linjiang=临江市|lishu=梨树县|liuhe=柳河县|longjing=龙井市|meihekou=梅河口市|mingyue=明月镇|minzhu=民主街道|shuangyang=双阳区|shulan=舒兰市|siping=四平市|songjianghe=松江河镇|songyuan=松原市|tonghua=通化市|tonghuashi=通化市|tumen=图们市|wangqing=汪清县|xinglongshan=兴隆山镇|yanbianchaoxianzuzizhizhou=延边朝鲜族自治州|yanji=延吉市|yantongshan=烟筒山镇|yushu=榆树市|zhengjiatun=郑家屯街道|zhenlai=镇赉县|hunchun=珲春市',
  JS: 'changzhou=常州市|huaian=淮安市|lianyungang=连云港市|nanjing=南京市|nantong=南通市|suqian=宿迁市|suzhou=苏州市|taizhou=泰州市|wuxi=无锡市|xuzhou=徐州市|yancheng=盐城市|yangzhou=扬州市|zhenjiang=镇江市',
  JX: 'fenyi=分宜县|ganzhou=赣州市|ganzhoushi=赣州市|guixi=贵溪市|ji\u2019an=吉安市|jianguang=剑光街道|jingdezhenshi=景德镇市|jiujiang=九江市|nanchang=南昌市|pingxiang=萍乡市|poyang=鄱阳县|shangrao=上饶市|xinyu=新余市|yichun=宜春市|jingdezhen=景德镇市',
  LN: 'anshan=鞍山市|beipiao=北票市|benxi=本溪市|changtu=昌图县|dalian=大连市|dalianwan=大连湾街道|dandong=丹东市|dashiqiao=大石桥市|dongling=东陵街道|fengcheng=凤城市|fushun=抚顺市|fuxin=阜新市|gaizhou=盖州市|haicheng=海城市|heishan=黑山县|huanren=桓仁镇|huludao=葫芦岛市|huludaoshi=葫芦岛市|hushitai=虎石台街道|jinzhou=锦州市|kaiyuan=开原市|kuandian=宽甸镇|lianshan=连山区|liaoyang=辽阳市|liaozhong=辽中区|linghai=凌海市|lingyuan=凌源市|nanpiao=南票区|nantai=南台镇|panjinshi=盘锦市|panshan=盘山县|pulandian=普兰店区|shenyang=沈阳市|sujiatun=苏家屯区|tieling=铁岭市|tielingshi=铁岭市|wafangdian=瓦房店市|xifeng=西丰县|xingcheng=兴城市|xinmin=新民市|xinxing=新兴街道|yebaishou=叶柏寿街道|yingkou=营口市|zhuanghe=庄河市|chaoyang=朝阳市',
  NM: 'baotou=包头市|chifeng=赤峰市|dongsheng=东胜区|e\u2019erguna=额尔古纳市|genhe=根河市|jining=集宁区|manzhouli=满洲里市|mositai=莫斯台街道|mujiayingzi=穆家营子镇|pingzhuang=平庄镇|shiguai=石拐区|tongliao=通辽市|wenquan=温泉街道|wuda=乌达区|wuhai=乌海市|zhalantun=扎兰屯市|bayannur=巴彦淖尔市|bayannurshi=巴彦淖尔市|erenhot=二连浩特市|hailar=海拉尔区|ulanhot=乌兰浩特市|xilinhot=锡林浩特市',
  NX: 'dawukou=大武口区|dongta=东塔镇|shitanjing=石炭井街道|shizuishan=石嘴山市|wuzhong=吴忠市|yinchuan=银川市|zhongwei=中卫市',
  QH: 'delingha=德令哈市|huangnanzangzuzizhizhou=黄南藏族自治州|xining=西宁市|yushuzangzuzizhizhou=玉树藏族自治州|golmud=格尔木市',
  SC: 'abazangzuqiangzuzizhizhou=阿坝藏族羌族自治州|bazhongshi=巴中市|chengdu=成都市|dadukou=大渡口街道|dazhou=达州市|deyang=德阳市|dongxi=东溪街道|fangting=方亭街道|fubao=福宝镇|gaoping=高坪区|guang\u2019an=广安市|guangyuan=广元市|jiancheng=简城街道|jiangyou=江油市|jiannan=剑南街道|kangding=康定市|langzhong=阆中市|leshan=乐山市|liangshanyizuzizhizhou=凉山彝族自治州|linqiong=临邛街道|luocheng=雒城街道|luzhou=泸州市|meishanshi=眉山市|mianyang=绵阳市|nanchong=南充市|nanlong=南隆街道|neijiang=内江市|panzhihua=攀枝花市|puji=普济镇|shuanghejiedao=双河镇|suining=遂宁市|taihe=太和街道|taiping=太平街道|tianpeng=天彭街道|tongchuan=通川区|xialiang=下两镇|xiantan=先滩镇|xichang=西昌市|xunchang=巡场镇|yanjiang=雁江区|yibin=宜宾市|yucheng=雨城区|zhongba=中坝街道|zigong=自贡市|barkam=马尔康市',
  SD: 'anqiu=安丘市|beizhai=北宅街道|bianzhuang=卞庄街道|binzhou=滨州市|boshan=博山区|chengyang=城阳区|dengzhou=登州街道|dezhou=德州市|dingtao=定陶区|dongcun=东村街道|feicheng=肥城市|gaomi=高密市|hanting=寒亭区|heze=菏泽市|jiamaying=甲马营镇|jiaozhou=胶州市|jiehu=界湖街道|jimo=即墨区|jinan=济南市|jining=济宁市|juye=巨野县|kuiju=奎聚街道|laiwu=莱芜区|laixi=莱西市|laiyang=莱阳市|laizhou=莱州市|laocheng=老城街道|liaocheng=聊城市|linyi=临沂市|longgang=龙港街道|mengyin=蒙阴县|mingshui=明水街道|mizhou=密州街道|nanding=南定镇|nanma=南麻街道|ninghai=宁海街道|ningyang=宁阳县|pingdu=平度市|pingyi=平邑县|pingyin=平阴县|qingdao=青岛市|qingyang=清洋街道|qingzhou=青州市|qufu=曲阜市|rizhao=日照市|shancheng=山城街道|shanting=山亭区|shazikou=沙子口街道|shengli=胜利街道|shizilu=十字路街道|shouguang=寿光市|sishui=泗水县|tai\u2019an=泰安市|taozhuang=陶庄镇|weifang=潍坊市|weihai=威海市|wenshang=汶上县|xiazhuang=夏庄街道|xindian=辛店街道|xintai=新泰市|yanggu=阳谷县|yanta=燕塔街道|yantai=烟台市|yanzhou=兖州区|yatou=崖头街道|yinzhu=隐珠街道|yishui=沂水县|yucheng=禹城市|zaozhuang=枣庄市|zhaoyuan=招远市|zhoucheng=州城街道|zhoucun=周村区|zhuangyuan=庄园街道|zibo=淄博市|zoucheng=邹城市',
  SH: 'songjiang=松江区|zhujiajiao=朱家角镇',
  SN: 'ankang=安康市|baojishi=宝鸡市|guozhen=郭镇|hancheng=韩城市|hanzhong=汉中市|huayin=华阴市|lintong=临潼区|tongchuanshi=铜川市|weinan=渭南市|xianyang=咸阳市|yanliang=阎良区|yulinshi=榆林市|yuxia=余下街道',
  SX: 'datong=大同市|datongshi=大同市|gutao=古陶镇|jiexiu=介休市|jincheng=晋城市|jinzhongshi=晋中市|linfen=临汾市|shuozhou=朔州市|taiyuan=太原市|xinzhi=辛置镇|xinzhou=忻州市|yangquan=阳泉市|yuanping=原平市|yuci=榆次区|yuncheng=运城市|changzhi=长治市',
  TJ: 'baijian=白涧镇|bamencheng=八门城镇|bangjun=邦均镇|beicang=北仓镇|beihuaidian=北淮淀镇|biaokou=俵口镇|dakoutun=大口屯镇|dazhongzhuang=大钟庄镇|dongshigu=东施古镇|erwangzhuang=尔王庄镇|hebeitun=河北屯镇|hexiwu=河西务镇|huogezhuang=霍各庄镇|lianzhuang=廉庄镇|lintingkou=林亭口镇|meichang=梅厂镇|panzhuang=潘庄镇|qingguang=青光镇|sangzi=桑梓镇|shangcang=上仓镇|xiditou=西堤头镇|xinkaikou=新开口镇|yangjinzhuang=杨津庄镇|yangliuqing=杨柳青镇|yinliu=洇溜镇|youguzhuang=尤古庄镇|zaojiacheng=造甲城镇|zhangjiawo=张家窝镇',
  TW: 'changhua=彰化县|chiayi=嘉义市',
  XJ: 'ailanmubage=艾兰木巴格街道|baijiantan=白碱滩区|changji=昌吉市|changjihuizuzizhizhou=昌吉回族自治州|fukang=阜康市|hami=哈密市|huocheng=霍城县|shache=莎车县|shihezi=石河子市|sishilichengzi=四十里城子镇|tacheng=塔城市|tachengdiqu=塔城地区|xinyuan=新源县|aksu=阿克苏市|aksudiqu=阿克苏地区|altay=阿勒泰市|altaydiqu=阿勒泰地区|aral=阿拉尔市|hotan=和田市|karamay=克拉玛依市|kashgar=喀什市|korla=库尔勒市|kuqa=库车市|turpan=吐鲁番市',
  XZ: 'jiangzi=江孜县|rikaze=日喀则市|saga=萨嘎县|qamdo=昌都市',
  YN: 'chuxiongyizuzizhizhou=楚雄彝族自治州|dali=大理市|dalibaizuzizhizhou=大理白族自治州|dehongdaizujingpozuzizhizhou=德宏傣族景颇族自治州|gejiu=个旧市|haikou=海口街道|honghehanizuyizuzizhizhou=红河哈尼族彝族自治州|jinghong=景洪市|kaihua=开化街道|kaiyuan=开远市|kunming=昆明市|lianran=连然街道|lijiang=丽江市|lincangshi=临沧市|longquan=龙泉街道|mabai=马白镇|majie=马街街道|miyang=弥阳街道|nujianglisuzuzizhizhou=怒江傈僳族自治州|qujing=曲靖市|shilin=石林街道|wenlan=文澜街道|wenshanzhuangzumiaozuzizhizhou=文山壮族苗族自治州|yuxi=玉溪市|zhaotong=昭通市|zhongshu=中枢街道|shangrila=香格里拉市',
  ZJ: 'deqing=德清县|dongyang=东阳市|fenghua=奉化区|fuyang=富阳区|haining=海宁市|hangzhou=杭州市|huangyan=黄岩区|huzhou=湖州市|jiaojiang=椒江区|jiashan=嘉善县|jiaxing=嘉兴市|jiaxingshi=嘉兴市|jinhua=金华市|jinxiang=金乡镇|kunyang=昆阳镇|lanxi=兰溪市|lianghu=梁湖街道|linhai=临海市|linping=临平区|lishui=丽水市|luqiao=路桥区|ningbo=宁波市|ninghai=宁海县|puyang=浦阳镇|quzhou=衢州市|shangyu=上虞区|shaoxing=绍兴市|shenjiamen=沈家门街道|taizhou=台州市|wenling=温岭市|wenzhou=温州市|xianju=仙居县|xiaoshan=萧山区|yiwu=义乌市|yuyao=余姚市|zhaobaoshan=招宝山街道|zhicheng=雉城街道|zhoushan=舟山市|zhuji=诸暨市',
};

let chinaCityByStateMap: Map<string, string> | null = null;
function lookupChinaCityByState(stateCode: string, normalizedCity: string): string | undefined {
  if (!chinaCityByStateMap) {
    chinaCityByStateMap = new Map();
    for (const [st, packed] of Object.entries(CHINA_CITY_BY_STATE_PACKED)) {
      for (const pair of packed.split('|')) { const i = pair.indexOf('='); if (i > 0) chinaCityByStateMap.set(`${st}:${pair.slice(0, i)}`, pair.slice(i + 1)); }
    }
  }
  return chinaCityByStateMap.get(`${stateCode}:${normalizedCity}`);
}

export function calculatePageCount(total: number, pageSize: number): number {
  const t = Number.isFinite(total) ? Math.max(0, total) : 0, s = Number.isFinite(pageSize) ? Math.floor(pageSize) : 0;
  return s <= 0 ? 1 : Math.max(1, Math.ceil(t / s));
}

const isEntityKey = (v: string | undefined): v is EntityKey => Boolean(v && ENTITY_KEYS.includes(v as EntityKey));
const interfaceDescription = (row: Record<string, unknown>): string => String(row.interface_description ?? row.description ?? '').trim();
const requestHeaders = (): Record<string, string> => httpAuthHeaders(true) as Record<string, string>;
const formatDateCell = (raw: unknown, zh: boolean) => { const s = String(raw || '').trim(); if (!s) return ''; const d = new Date(s); return Number.isNaN(d.getTime()) ? s : d.toLocaleString(zh ? 'zh-CN' : 'en-US', { hour12: false }); };

function formatErrorDetail(detail: any): string {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map((e: any) => (typeof e === 'object' && e?.msg ? `${Array.isArray(e.loc) ? e.loc[e.loc.length - 1] : 'field'}: ${e.msg}` : String(e))).join('; ');
  return typeof detail === 'object' ? JSON.stringify(detail) : 'Request failed';
}

function humanizeCredentialError(message: string, zh: boolean): string {
  const v = String(message || '').trim(), n = v.toLowerCase();
  const hit = ([
    ['old_password is incorrect', '当前密码不正确，请确认输入的是凭据中心中保存的旧密码。', 'The current password is incorrect. Check the old password stored in the credential center.'],
    ['old_enable_password is incorrect', '当前 Enable 密码不正确，请确认输入的是凭据中心中保存的旧 Enable 密码。', 'The current Enable password is incorrect. Check the old Enable password stored in the credential center.'],
    ['old_password is required', '修改登录密码前必须填写当前密码。', 'Enter the current password before changing the login password.'],
    ['old_enable_password is required', '修改 Enable 密码前必须填写当前 Enable 密码。', 'Enter the current Enable password before changing the Enable password.'],
    ['username or account role changes must be submitted separately', '密码修改不能同时修改用户名或账号角色，请先单独保存身份信息，再修改密码。', 'Save username or account role changes separately before changing the password.'],
  ] as const).find(([k]) => n.includes(k));
  return hit ? (zh ? hit[1] : hit[2]) : v;
}

async function apiFetchJson(url: string, signal?: AbortSignal) {
  const res = await fetch(url, { headers: requestHeaders(), signal });
  const json = await res.json();
  if (!res.ok || !json.success) throw new Error(formatErrorDetail(json.detail || json.message));
  return json.data;
}
const apiList = async <T,>(url: string, signal?: AbortSignal): Promise<T[]> => ((await apiFetchJson(url, signal)) || []) as T[];
async function apiListPage<T>(url: string, signal?: AbortSignal) {
  const d = (await apiFetchJson(url, signal)) || {};
  return {
    items: (Array.isArray(d) ? d : (d.items || [])) as T[],
    total: Number(d.total || 0), page: Number(d.page || 1), page_size: Number(d.page_size || 20), total_pages: Number(d.total_pages || 1),
    summary: (d.summary || {}) as Record<string, number>,
    site_summary: (Array.isArray(d.site_summary) ? d.site_summary : []) as Array<{ key: string; label: string; count: number }>,
    tree: (Array.isArray(d.tree) ? d.tree : []) as any[],
  };
}
async function apiVlanDetails(vlanPk: string, params: URLSearchParams, signal: AbortSignal): Promise<VlanDetailFields> {
  const q = params.toString();
  const res = await fetch(`/api/cmdb/vlans/${encodeURIComponent(vlanPk)}/details${q ? `?${q}` : ''}`, { headers: requestHeaders(), signal });
  const json = await res.json().catch(() => ({}));
  if (!res.ok || !json.success) { const err: any = new Error(formatErrorDetail(json.detail || json.message)); err.status = res.status; throw err; }
  const d = json.data || {};
  return { port_detail_rows: Array.isArray(d.port_detail_rows) ? d.port_detail_rows : [], endpoint_details: Array.isArray(d.endpoint_details) ? d.endpoint_details : [], meta: d.meta && typeof d.meta === 'object' ? d.meta : {} };
}
async function apiSend(url: string, method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', body?: Record<string, unknown>): Promise<any> {
  const res = await fetch(url, { method, headers: requestHeaders(), body: body ? JSON.stringify(body) : undefined });
  const json = await res.json().catch(() => ({ success: res.ok }));
  if (!res.ok || json.success === false) throw new Error(formatErrorDetail(json.detail || json.message));
  return json;
}

function dedupeSiteRows<T extends Record<string, any>>(rows: T[]): T[] {
  const merged = new Map<string, T>();
  rows.forEach(row => {
    const key = String(row.site_code || '').trim().toLowerCase() || String(row.site_name || '').trim().toLowerCase();
    if (!key) return;
    const existing = merged.get(key);
    if (!existing) { merged.set(key, row); return; }
    const combined: Record<string, any> = { ...existing };
    Object.keys(row).forEach(f => { if ((combined[f] == null || String(combined[f] || '').trim() === '') && row[f] != null && String(row[f]).trim() !== '') combined[f] = row[f]; });
    merged.set(key, combined as T);
  });
  return Array.from(merged.values()).sort((a, b) => String(a.site_name || a.site_code || '').localeCompare(String(b.site_name || b.site_code || '')));
}

const vlanDetailsCacheKey = (row: any) => { const pk = String(row?.vlan_pk ?? row?.id ?? '').trim(); return pk ? JSON.stringify([pk, String(row?.site_id ?? ''), String(row?.device_id ?? '')]) : ''; };

function interfaceMonitoringProfile(row: Record<string, unknown>): InterfaceMonitoringProfile {
  const n = row.monitoring_profile && typeof row.monitoring_profile === 'object' ? row.monitoring_profile as Record<string, unknown> : row;
  const role = String(n.interface_role || 'unclassified').trim().toLowerCase();
  const pct = (v: unknown, fb: number) => { const p = Number(v); return Number.isFinite(p) && p >= 0 && p <= 100 ? p : fb; };
  return {
    interface_role: INTERFACE_ROLE_OPTIONS.some(o => o.value === role) ? role : 'unclassified',
    utilization_warn_pct: pct(n.utilization_warn_pct, INTERFACE_MONITORING_DEFAULTS.utilization_warn_pct),
    utilization_high_pct: pct(n.utilization_high_pct, INTERFACE_MONITORING_DEFAULTS.utilization_high_pct),
    utilization_critical_pct: pct(n.utilization_critical_pct, INTERFACE_MONITORING_DEFAULTS.utilization_critical_pct),
  };
}

const phoneRuleForCountry = (isoCode?: string): PhoneRule => COUNTRY_PHONE_RULES[isoCode || 'CN'] || { callingCode: COUNTRY_CALLING_CODES[isoCode || 'CN'] || '86', minDigits: 6, maxDigits: 15 };
const phoneLocalValue = (raw: unknown, rule: PhoneRule): string => { const v = String(raw ?? '').trim().replace(/[\s()-]/g, ''), p = `+${rule.callingCode}`; return v.startsWith(p) ? v.slice(p.length) : v.replace(/^\+/, ''); };
const composePhoneValue = (local: string, rule: PhoneRule): string => { const d = local.replace(/\D/g, ''); return d ? `+${rule.callingCode}${d}` : ''; };

function siteContactError(field: SiteContactField, raw: unknown, required: boolean, zh: boolean, rule = phoneRuleForCountry()): string {
  const v = String(raw ?? '').trim();
  if (!v) return !required ? '' : field === 'contact_name' ? (zh ? '请输入联系人姓名' : 'Contact name is required') : field === 'contact_phone' ? (zh ? '请输入联系电话' : 'Contact phone is required') : (zh ? '请输入联系邮箱' : 'Contact email is required');
  if (field === 'contact_name' && !/^[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z· .'-]{1,49}$/.test(v)) return zh ? '联系人姓名需为2-50个中文或英文字符' : 'Contact name must contain 2-50 Chinese or English letters';
  if (field === 'contact_phone') {
    const local = phoneLocalValue(v, rule), p = `+${rule.callingCode}`;
    if (!v.startsWith(p) || !/^\d+$/.test(local) || local.length < rule.minDigits || local.length > rule.maxDigits || (rule.pattern && !rule.pattern.test(local))) {
      const span = rule.minDigits === rule.maxDigits ? `${rule.minDigits}` : `${rule.minDigits}-${rule.maxDigits}`;
      return zh ? `请输入 ${p} 加 ${span} 位号码` : `Enter ${p} followed by ${span} digits`;
    }
  }
  if (field === 'contact_email' && (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v) || v.length > 254)) return zh ? '请输入有效的邮箱地址' : 'Enter a valid email address';
  return '';
}

async function fetchLocalGeoData<T>(file: string): Promise<T> {
  const c = new AbortController(), id = globalThis.setTimeout(() => c.abort(), 8000);
  try { const r = await fetch(`/data/geo/${file}`, { signal: c.signal }); if (!r.ok) throw new Error(`Geo data request failed: ${r.status}`); return await r.json() as T; }
  finally { globalThis.clearTimeout(id); }
}

const countryDisplayName = (c: GeoCountry) => { try { return new Intl.DisplayNames(['zh-CN'], { type: 'region' }).of(c.isoCode) || c.name; } catch { return c.name; } };
const stateDisplayName = (s: GeoState) => (s.countryCode === 'CN' ? (CHINA_STATE_LABELS[s.isoCode] || s.name) : s.name);
const cityDisplayName = (c: GeoCity) => (c.countryCode !== 'CN' ? c.name : (lookupChinaCityByState(c.stateCode, c.name.replace(/[\s-]/g, '').toLowerCase()) || CHINA_CITY_LABELS[c.name.replace(/[\s-]/g, '')] || c.name));
const normalizeAdminGeoName = (raw: string) => raw.trim().toLowerCase().replace(/(壮族自治区|回族自治区|维吾尔自治区|特别行政区|自治区|省|市)$/g, '').trim();
const matchesGeoValue = (val: string, ...cands: string[]) => { const n = val.trim().toLowerCase(); if (!n) return false; if (cands.some(c => c.trim().toLowerCase() === n)) return true; const s = normalizeAdminGeoName(val); return Boolean(s) && cands.some(c => normalizeAdminGeoName(c) === s); };
const splitVlanValues = (v: unknown, sep: RegExp = /[;\n]+/): string[] => (Array.isArray(v) ? v.flatMap(i => splitVlanValues(i, sep)) : String(v ?? '').trim().split(sep).map(i => i.trim()).filter(Boolean));

const SearchableGeoSelect: React.FC<{ value: string; options: GeoSelectOption[]; placeholder: string; emptyText: string; allowCustom?: boolean; disabled?: boolean; onChange: (v: string) => void }> = ({ value, options, placeholder, emptyText, disabled, onChange, allowCustom = false }) => {
  const rootRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const displayValue = options.find(o => o.value === value)?.label || value;
  const filtered = useMemo(() => { const q = query.trim().toLocaleLowerCase(); return q ? options.filter(o => `${o.label} ${o.value} ${o.searchText || ''}`.toLocaleLowerCase().includes(q)) : options; }, [options, query]);
  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e: PointerEvent) => { if (!rootRef.current?.contains(e.target as Node)) { setOpen(false); setQuery(''); } };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [open]);
  const choose = (next: string) => { onChange(next); setOpen(false); setQuery(''); };
  return (
    <div ref={rootRef} className="relative">
      <div className={`flex items-center rounded-xl border bg-white transition-all ${open ? 'border-[#0052D9] ring-2 ring-[#0052D9]/15' : 'border-black/10'} ${disabled ? 'bg-slate-50' : ''}`}>
        <Search size={14} className="ml-3 shrink-0 text-black/35" />
        <input data-bare-input="true" type="search" value={open ? query : displayValue} placeholder={open ? '输入名称或拼音搜索…' : placeholder} disabled={disabled} onFocus={() => { setOpen(true); setQuery(''); }} onChange={e => { setOpen(true); setQuery(e.target.value); }} onKeyDown={e => { if (e.key === 'Escape') { setOpen(false); setQuery(''); } if (e.key === 'Enter' && (filtered[0] || (allowCustom && query.trim()))) choose(filtered[0]?.value || query.trim()); }} className="min-w-0 flex-1 border-0 bg-transparent px-2 py-2 text-sm text-slate-800 shadow-none outline-none focus:border-0 focus:shadow-none focus:ring-0 disabled:cursor-not-allowed disabled:text-black/35" />
        <button type="button" disabled={disabled} onClick={() => { setOpen(p => !p); setQuery(''); }} className="px-3 py-2 text-black/35 hover:text-[#0052D9] disabled:cursor-not-allowed" aria-label="打开选项"><span className="text-xs">⌄</span></button>
      </div>
      {open && !disabled && (
        <div className="absolute left-0 right-0 top-[calc(100%+6px)] z-[120] max-h-60 overflow-y-auto rounded-xl border border-black/10 bg-white p-1.5 shadow-xl">
          <button type="button" onClick={() => choose('')} className={`w-full rounded-lg px-3 py-2 text-left text-xs ${!value ? 'bg-cyan-50 text-cyan-700' : 'text-black/50 hover:bg-slate-50'}`}>{placeholder}</button>
          {filtered.map(o => (
            <button type="button" key={`${o.value}-${o.label}`} onClick={() => choose(o.value)} className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm ${o.value === value ? 'bg-cyan-50 text-cyan-700' : 'text-[#164e63] hover:bg-slate-50'}`}>
              <span className="truncate">{o.label}</span>{o.value === value && <Check size={14} className="shrink-0" />}
            </button>
          ))}
          {allowCustom && query.trim() && !filtered.some(o => o.value.toLocaleLowerCase() === query.trim().toLocaleLowerCase()) && (
            <button type="button" onClick={() => choose(query.trim())} className="mt-1 w-full rounded-lg border-t border-black/5 px-3 py-2 text-left text-xs text-cyan-700 hover:bg-cyan-50">使用“{query.trim()}”作为自定义值</button>
          )}
          {!filtered.length && <div className="px-3 py-3 text-xs text-black/40">{emptyText}</div>}
        </div>
      )}
    </div>
  );
};

const roFields = (pairs: Array<[string, string, string, Partial<FieldDef>?]>): FieldDef[] =>
  pairs.map(([key, label, labelEn, extra]) => ({ key, label, labelEn, hideInForm: true, ...extra }));

const FIELD_DEFS: Record<EntityKey, FieldDef[]> = {
  credentials: [
    { key: 'credential_name', label: '凭据名称', labelEn: 'Name', required: true },
    { key: 'credential_type', label: '类型', labelEn: 'Type', type: 'select', options: CRED_TYPE_OPTS },
    { key: 'username', label: '用户名', labelEn: 'Username' },
    { key: 'account_role', label: '账号角色', labelEn: 'Account Role', type: 'select', options: CRED_ROLE_OPTS },
    { key: 'old_password', label: '旧密码', labelEn: 'Current Password', type: 'password', hideInTable: true, hideInCreate: true },
    { key: 'old_enable_password', label: '旧 Enable 密码', labelEn: 'Current Enable Password', type: 'password', hideInTable: true, hideInCreate: true, ciscoOnly: true },
    { key: 'password', label: '密码', labelEn: 'Password', type: 'password', hideInTable: true, secretFlag: 'has_password' },
    { key: 'enable_password', label: 'Enable 密码', labelEn: 'Enable Password', type: 'password', hideInTable: true, ciscoOnly: true, secretFlag: 'has_enable_password' },
    { key: 'snmp_community', label: 'SNMP Community', labelEn: 'SNMP Community', type: 'password', hideInTable: true, secretFlag: 'has_snmp_community' },
    { key: 'snmp_server', label: 'SNMP Server 地址', labelEn: 'SNMP Server Address', hideInTable: true },
    { key: 'devices', label: '关联设备', labelEn: 'Associated Devices', hideInForm: true },
  ],
  devices: roFields([['hostname', '设备名称', 'Hostname'], ['ip_address', '管理IP', 'Management IP'], ['platform', '平台', 'Platform'], ['os_version', '软件小版本', 'Minor Version'], ['role', '设备角色', 'Device role'], ['status', '状态', 'Status'], ['site_id', '站点', 'Site'], ['interface_count', '接口数', 'Interfaces'], ['ip_count', 'IP数', 'IPs']]),
  interfaces: roFields([
    ['device_hostname', '所属设备', 'Device'],
    ['device_ip', '设备IP', 'Device IP', { hideInTable: true }],
    ['interface_name', '接口名称', 'Interface'],
    ['interface_ip', '接口IP', 'Interface IP'],
    ['oper_status', '运行 / 管理状态', 'Oper / Admin Status'],
    ['admin_status', '管理状态', 'Admin Status', { hideInTable: true }],
    ['vrf_name', 'VRF', 'VRF'],
    ['description', '接口描述', 'Interface description', { hideInTable: true }],
  ]),
  sites: [
    { key: 'site_code', label: '站点编码', labelEn: 'Site Code', hideInForm: true, hideInTable: true },
    { key: 'site_name', label: '站点名称', labelEn: 'Site Name', required: true },
    { key: 'country', label: '国家', labelEn: 'Country', hideInTable: true }, { key: 'state_province', label: '省份 / 州', labelEn: 'Province / State' },
    { key: 'city', label: '城市', labelEn: 'City' }, { key: 'district', label: '区县', labelEn: 'District / County', hideInTable: true },
    { key: 'contact_name', label: '联系人', labelEn: 'Contact', maxLength: 50, placeholder: '可选，如 张三' },
    { key: 'contact_phone', label: '联系电话', labelEn: 'Contact Phone', type: 'tel', maxLength: 32, inputMode: 'tel', placeholder: '可选，如 13800000000' },
    { key: 'contact_email', label: '联系邮箱', labelEn: 'Contact Email', type: 'email', hideInTable: true, maxLength: 254, inputMode: 'email', placeholder: '可选，如 ops@example.com' },
    { key: 'timezone', label: '时区', labelEn: 'Timezone', hideInTable: true, placeholder: 'Asia/Shanghai' }, { key: 'address', label: '详细地址', labelEn: 'Address', hideInTable: true },
    { key: 'status', label: '状态', labelEn: 'Status', type: 'select', options: SITE_STATUS_OPTS }, { key: 'created_at', label: '创建时间', labelEn: 'Created At', hideInForm: true, hideInTable: true },
  ],
  vrfs: [{ key: 'vrf_name', label: 'VRF 名称', labelEn: 'VRF Name', required: true }, { key: 'rd', label: 'RD', labelEn: 'RD', placeholder: '65000:1' }, { key: 'description', label: '描述', labelEn: 'Description', hideInTable: true }],
  vlans: [
    ...roFields([
      ['device_hostname', '设备名称', 'Device', { hideInTable: true }], ['device_ip', '设备 IP', 'Device IP', { hideInTable: true }],
      ['site_name', '站点', 'Site'], ['vrf_name', 'VRF', 'VRF'], ['prefixes', '网段', 'Prefixes'], ['gateway', '网关地址', 'Gateway'],
      ['gateway_device', '网关设备', 'Gateway Device'], ['svi_interfaces', '三层接口', 'VLANIF / SVI'], ['port_details', '端口描述', 'Port Descriptions'],
      ['undocumented_port_count', '缺少描述', 'Missing Descriptions'], ['device_count', '设备数', 'Devices'], ['port_count', '端口数', 'Ports'],
      ['mac_count', 'MAC 数', 'MACs'], ['arp_count', 'ARP 数', 'ARPs'], ['business_systems', '业务系统', 'Business Systems'], ['last_discovered_at', '最近发现', 'Last Discovered'],
    ]),
    { key: 'vlan_id', label: 'VLAN ID', labelEn: 'VLAN ID', type: 'number', required: true, placeholder: '1-4094' },
    { key: 'name', label: '名称', labelEn: 'Name', required: true },
    { key: 'site_id', label: '站点', labelEn: 'Site', type: 'select' },
    { key: 'status', label: '状态', labelEn: 'Status', type: 'select', options: VLAN_STATUS_OPTS },
  ],
  'vlan-business': [
    { key: 'vlan_id', label: 'VLAN', labelEn: 'VLAN', type: 'select', required: true }, { key: 'site_id', label: '站点', labelEn: 'Site', type: 'select' },
    { key: 'vrf_id', label: 'VRF', labelEn: 'VRF', type: 'select' }, { key: 'business_system', label: '业务系统', labelEn: 'Business System', required: true },
    { key: 'department', label: '部门', labelEn: 'Department', required: true }, { key: 'owner', label: '负责人', labelEn: 'Owner', required: true },
    { key: 'business_level', label: '业务等级', labelEn: 'Business Level', type: 'select', hideInTable: true, options: [{ value: 'P1', label: 'P1（关键）', labelEn: 'P1' }, { value: 'P2', label: 'P2（重要）', labelEn: 'P2' }, { value: 'P3', label: 'P3（一般）', labelEn: 'P3' }, { value: 'P4', label: 'P4（低）', labelEn: 'P4' }] },
    { key: 'status', label: '状态', labelEn: 'Status', type: 'select', options: [{ value: 'active', label: '启用', labelEn: 'Active' }, { value: 'planned', label: '规划中', labelEn: 'Planned' }, { value: 'retired', label: '已停用', labelEn: 'Retired' }] },
    { key: 'description', label: '描述', labelEn: 'Description', hideInTable: true }, { key: 'updated_at', label: '最后确认', labelEn: 'Last Confirmed', hideInForm: true, hideInTable: true },
  ],
};

const TAB_LABELS: Record<EntityKey, [string, string]> = {
  credentials: ['凭据中心', 'Credentials'], devices: ['设备骨架', 'Devices'], interfaces: ['接口骨架', 'Interfaces'],
  sites: ['站点', 'Sites'], vrfs: ['VRF', 'VRFs'], vlans: ['VLAN', 'VLANs'], 'vlan-business': ['VLAN业务', 'VLAN Business'],
};
const endpointFor = (key: EntityKey, id?: string) => {
  const base = key === 'credentials' ? '/api/credentials' : key === 'vlan-business' ? '/api/cmdb/vlan-business-bindings' : `/api/cmdb/${key}`;
  return id ? `${base}/${id}` : base;
};

const CmdbManagementTab: React.FC<Props> = ({ language, cmdbPage, currentUser }) => {
  const zh = language !== 'en', lang = zh ? 'zh' : 'en';
  const isMobile = useIsMobile();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const exportTableRef = useRef<HTMLTableElement>(null);
  const resolveTabFromRoute = (pageKey: string | undefined, tabParam: string | null): EntityKey => {
    if (pageKey === 'vlans' && tabParam === 'business') return 'vlan-business';
    if (pageKey === 'interfaces' && tabParam === 'vrfs') return 'vrfs';
    return isEntityKey(pageKey) ? pageKey : 'credentials';
  };
  const [tab, setTab] = useState<EntityKey>(() => resolveTabFromRoute(cmdbPage, searchParams.get('tab')));
  useEffect(() => {
    const resolved = resolveTabFromRoute(cmdbPage, searchParams.get('tab'));
    setTab(prev => {
      if (prev === resolved) return prev;
      setPage(1);
      setInterfacePage(1);
      return resolved;
    });
  }, [cmdbPage, searchParams]);
  const switchSubTab = (next: EntityKey) => {
    if (next !== tab) {
      setPage(1);
      setInterfacePage(1);
      setRows([]);
      setError('');
      setTab(next);
    }
    const nextParams = new URLSearchParams(searchParams);
    if (next === 'vlan-business') nextParams.set('tab', 'business');
    else if (next === 'vrfs') nextParams.set('tab', 'vrfs');
    else nextParams.delete('tab');
    setSearchParams(nextParams, { replace: true });
  };
  const [rows, setRows] = useState<any[]>([]);
  const [sites, setSites] = useState<any[]>([]);
  const [vrfs, setVrfs] = useState<any[]>([]);
  const [vlanCatalog, setVlanCatalog] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const loadRequestRef = useRef(0);
  const listControllerRef = useRef<AbortController | null>(null);
  useEffect(() => { if (tab !== 'interfaces' || !notice) return; const t = window.setTimeout(() => setNotice(''), 8000); return () => window.clearTimeout(t); }, [tab, notice]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [search, setSearch] = useState('');
  const [serverSearchQuery, setServerSearchQuery] = useState('');
  const [credentialFilter, setCredentialFilter] = useState<'all' | 'ssh' | 'snmp' | 'unbound'>('all');
  const [vlanSearchInput, setVlanSearchInput] = useState('');
  const [vlanSearchQuery, setVlanSearchQuery] = useState('');
  const [vlanBusinessStatusFilter, setVlanBusinessStatusFilter] = useState('');
  const [vlanSiteFilter, setVlanSiteFilter] = useState('');
  const [vlanStatusFilter, setVlanStatusFilter] = useState('all');
  const [vlanListMeta, setVlanListMeta] = useState({ total: 0, page: 1, page_size: 10, summary: { total: 0, gateways: 0, arp: 0, mac: 0, unbound: 0 } });
  const [interfaceSearchInput, setInterfaceSearchInput] = useState('');
  const [interfaceSearchQuery, setInterfaceSearchQuery] = useState('');
  const [interfacePage, setInterfacePage] = useState(1);
  const [interfacePageSize, setInterfacePageSize] = useState(10);
  const [interfaceListMeta, setInterfaceListMeta] = useState({ total: 0, summary: { total: 0, with_ip: 0, oper_up: 0, with_links: 0 } });
  const [genericListMeta, setGenericListMeta] = useState({ total: 0, page: 1, page_size: 10 });
  const [vlanBusinessListMeta, setVlanBusinessListMeta] = useState({ total: 0, page: 1, page_size: 10 });
  const [vlanCatalogState, setVlanCatalogState] = useState({ searchInput: '', query: '', page: 1, total: 0, loading: false, error: '', retryKey: 0 });
  const [interfaceSyncing, setInterfaceSyncing] = useState(false);
  const [vrfSyncing, setVrfSyncing] = useState(false);
  const [interfaceJobStatus, setInterfaceJobStatus] = useState<any | null>(null);
  const [interfaceJobSummary, setInterfaceJobSummary] = useState<any | null>(null);
  const [credentialJobStatus, setCredentialJobStatus] = useState<any | null>(null);
  const [credentialJobDetailsOpen, setCredentialJobDetailsOpen] = useState(true);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<any | null>(null);
  const [form, setForm] = useState<Record<string, any>>({});
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [visiblePasswordFields, setVisiblePasswordFields] = useState<Record<string, boolean>>({});
  const [confirmDelete, setConfirmDelete] = useState<any | null>(null);
  const [siteReplacementId, setSiteReplacementId] = useState('');
  const [deleteError, setDeleteError] = useState('');
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const savingRef = useRef(false);
  const deletingRef = useRef(false);
  const sitesLoadedRef = useRef(false);
  const vrfsLoadedRef = useRef(false);
  const sitesAbortRef = useRef<AbortController | null>(null);
  const vrfsAbortRef = useRef<AbortController | null>(null);
  const [credentialDeviceDetails, setCredentialDeviceDetails] = useState<Record<string, any[]>>({});
  const [openDevicePopover, setOpenDevicePopover] = useState<{ id: string; rect: { top: number; bottom: number; left: number; right: number } } | null>(null);
  const openDevicePopoverId = openDevicePopover?.id ?? null;
  const setOpenDevicePopoverId = (id: string | null) => setOpenDevicePopover(id ? (prev => (prev?.id === id ? prev : null)) : null);
  const [credentialDeviceLoading, setCredentialDeviceLoading] = useState<Record<string, boolean>>({});
  const [deviceListModal, setDeviceListModal] = useState<{ credentialId: string; credentialName: string } | null>(null);
  const [deviceListState, setDeviceListState] = useState<{ items: any[]; total: number; page: number; qInput: string; q: string; loading: boolean; error: string; reloadKey: number }>({
    items: [], total: 0, page: 1, qInput: '', q: '', loading: false, error: '', reloadKey: 0,
  });
  useEffect(() => {
    if (!deviceListModal) return undefined;
    const c = new AbortController();
    const p = new URLSearchParams({ q: deviceListState.q, page: String(deviceListState.page), page_size: String(CREDENTIAL_DEVICES_PAGE_SIZE) });
    setDeviceListState(s => ({ ...s, loading: true, error: '' }));
    apiFetchJson(`/api/credentials/${encodeURIComponent(deviceListModal.credentialId)}/devices?${p}`, c.signal)
      .then((d: any) => {
        if (!c.signal.aborted) {
          setDeviceListState(s => ({ ...s, items: Array.isArray(d?.items) ? d.items : [], total: Number(d?.total || 0) }));
        }
      })
      .catch((err: any) => {
        if (!c.signal.aborted && err?.name !== 'AbortError') {
          setDeviceListState(s => ({ ...s, items: [], error: err?.message || String(err) }));
        }
      })
      .finally(() => { if (!c.signal.aborted) setDeviceListState(s => ({ ...s, loading: false })); });
    return () => c.abort();
  }, [deviceListModal, deviceListState.page, deviceListState.q, deviceListState.reloadKey]);
  useEffect(() => {
    if (!openDevicePopoverId) return undefined;
    const close = () => setOpenDevicePopover(null);
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close(); };
    const onDown = (e: PointerEvent) => { if (!(e.target as HTMLElement)?.closest?.('[data-cred-device-popover]')) close(); };
    const onScroll = (e: Event) => { if (!(e.target as HTMLElement)?.closest?.('[data-cred-device-popover-panel]')) close(); };
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', onDown);
    window.addEventListener('resize', close);
    document.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onDown);
      window.removeEventListener('resize', close);
      document.removeEventListener('scroll', onScroll, true);
    };
  }, [openDevicePopoverId]);
  const [bindingModal, setBindingModal] = useState<{ credentialId: string; credentialName: string; deviceId: string; deviceName: string; bindingRole: 'normal' | 'admin' } | null>(null);
  const [bindingAction, setBindingAction] = useState<'replace' | 'unbind'>('replace');
  const [replacementCredentialId, setReplacementCredentialId] = useState('');
  const [bindingSaving, setBindingSaving] = useState(false);
  const [bindingError, setBindingError] = useState('');
  const [interfaceProfileModal, setInterfaceProfileModal] = useState<{ row: any; profile: InterfaceMonitoringProfile } | null>(null);
  const [interfaceProfileForm, setInterfaceProfileForm] = useState<InterfaceMonitoringProfileForm>({
    interface_role: 'unclassified', utilization_warn_pct: String(INTERFACE_MONITORING_DEFAULTS.utilization_warn_pct),
    utilization_high_pct: String(INTERFACE_MONITORING_DEFAULTS.utilization_high_pct), utilization_critical_pct: String(INTERFACE_MONITORING_DEFAULTS.utilization_critical_pct),
  });
  const [interfaceProfileFieldErrors, setInterfaceProfileFieldErrors] = useState<Record<string, string>>({});
  const [interfaceProfileError, setInterfaceProfileError] = useState('');
  const [interfaceProfileSaving, setInterfaceProfileSaving] = useState(false);
  const [vlanDetailRow, setVlanDetailRow] = useState<any | null>(null);
  const [vlanDetailLoading, setVlanDetailLoading] = useState(false);
  const [vlanDetailError, setVlanDetailError] = useState<{ message: string; status?: number } | null>(null);
  const vlanDetailCacheRef = useRef(new Map<string, VlanDetailFields>());
  const vlanDetailReqRef = useRef(0);
  const vlanDetailAbortRef = useRef<AbortController | null>(null);
  const [siteImport, setSiteImport] = useState({ open: false, fileName: '', rows: [] as SiteImportRow[], errors: [] as SiteImportError[], importing: false });
  const [credImport, setCredImport] = useState({ open: false, fileName: '', rows: [] as CredentialImportRow[], errors: [] as CredentialImportError[], importing: false });
  const [credTransferBusy, setCredTransferBusy] = useState({ exporting: false, template: false });
  const siteImportInputRef = useRef<HTMLInputElement | null>(null);
  const siteImportTriggerRef = useRef<HTMLButtonElement | null>(null);
  const credentialImportInputRef = useRef<HTMLInputElement | null>(null);
  const credentialImportTriggerRef = useRef<HTMLButtonElement | null>(null);
  const [geoCatalog, setGeoCatalog] = useState<GeoCatalog | null>(null);
  const [geoCityCache, setGeoCityCache] = useState<Record<string, GeoCity[]>>({});
  const [geoDistrictCache, setGeoDistrictCache] = useState<Record<string, GeoDistrict[]>>({});
  const [geoState, setGeoState] = useState({ loading: false, cityLoading: false, error: '', cityError: '' });
  const isReadOnlyTab = tab === 'devices' || tab === 'interfaces';
  const role = currentUser?.role;
  const isAdministrator = role === 'Administrator';
  const canWrite = !role || role === 'Operator' || role === 'Administrator';
  const canDelete = !role || role === 'Administrator';
  const canEditInterfaceProfile = canWrite;
  const serverPaginatedTab = tab === 'sites' || tab === 'vrfs' || tab === 'vlans' || tab === 'vlan-business';
  const appliedSearch = tab === 'interfaces' ? interfaceSearchQuery : tab === 'vlans' ? vlanSearchQuery : serverPaginatedTab ? serverSearchQuery : '';
  const showCiscoEnablePasswordField = tab === 'credentials' && shouldShowEnablePasswordField(form.credential_type, form.enable_password_enabled === true, editing);
  const restoreFocus = (ref: React.RefObject<HTMLButtonElement | null>) => window.requestAnimationFrame(() => ref.current?.focus());
  const closeSiteImport = useCallback(() => { if (!siteImport.importing) { setSiteImport(s => ({ ...s, open: false })); restoreFocus(siteImportTriggerRef); } }, [siteImport.importing]);
  const closeCredentialImport = useCallback(() => { if (!credImport.importing) { setCredImport(s => ({ ...s, open: false })); restoreFocus(credentialImportTriggerRef); } }, [credImport.importing]);
  useEffect(() => () => { vlanDetailReqRef.current += 1; vlanDetailAbortRef.current?.abort(); }, []);
  const loadCredentialJob = useCallback(async (jobId: string, signal: AbortSignal) => { const p = await apiRequest<any>(`/api/jobs/${encodeURIComponent(jobId)}`, { signal }); return { ...(p.data || p), job_id: jobId }; }, []);
  useJobPolling({
    jobId: credentialJobStatus?.job_id, loadJob: loadCredentialJob, onJob: setCredentialJobStatus, intervalMs: 3000,
    onTerminal: useCallback((job: any) => setNotice(zh ? `密码同步任务 ${job.job_id}：${job.status}，成功 ${job.success_count || 0} 台，失败 ${job.failed_count || 0} 台。${job.status === 'succeeded' ? '凭据中心已更新。' : '凭据中心仍保持原值。'}` : `Password sync job ${job.job_id}: ${job.status}; ${job.success_count || 0} succeeded, ${job.failed_count || 0} failed.`), [zh]),
    onUnauthorized: useCallback(() => setNotice(zh ? '登录状态已失效，请重新登录以查看任务进度。' : 'Your session expired. Sign in again to view job progress.'), [zh]),
  });
  const siteById = useMemo(() => new Map(sites.map(s => [String(s.id), s])), [sites]);
  const vrfById = useMemo(() => new Map(vrfs.map(v => [String(v.id), v])), [vrfs]);
  const geoLookupMaps = useMemo(() => {
    const countryMap = new Map<string, GeoCountry>();
    const cnStateMap = new Map<string, GeoState>();
    const register = <T,>(map: Map<string, T>, item: T, values: string[]) => {
      for (const raw of values) {
        const lower = raw.trim().toLowerCase();
        if (lower && !map.has(lower)) map.set(lower, item);
        const norm = normalizeAdminGeoName(raw);
        if (norm && !map.has(norm)) map.set(norm, item);
      }
    };
    for (const c of geoCatalog?.countries || []) {
      register(countryMap, c, [c.name, c.isoCode, countryDisplayName(c)]);
    }
    for (const s of geoCatalog?.states || []) {
      if (s.countryCode === 'CN') register(cnStateMap, s, [s.name, s.isoCode, stateDisplayName(s)]);
    }
    return { countryMap, cnStateMap };
  }, [geoCatalog]);
  const vrfOptions = useMemo(() => [{ value: '', label: 'Default', labelEn: '(default)' }, ...vrfs.map(v => ({ value: v.id, label: v.vrf_name, labelEn: v.vrf_name }))], [vrfs]);
  const siteOptions = useMemo(() => [{ value: '', label: '（无）', labelEn: '(none)' }, ...sites.map(s => { const name = s.site_name || s.site_code || s.id; return { value: s.id, label: name, labelEn: name }; })], [sites]);
  const vlanBusinessOptions = useMemo(() => {
    const selectedSite = String(form.site_id || ''), map = new Map<string, any>();
    vlanCatalog.filter(v => String(v.site_id || '') === selectedSite).forEach(v => { const k = `${selectedSite}:${v.vlan_id}`; if (!map.has(k)) map.set(k, v); });
    const scoped = Array.from(map.values()).sort((a, b) => Number(a.vlan_id || 0) - Number(b.vlan_id || 0));
    const options = scoped.map(v => ({ value: String(v.vlan_id), label: `VLAN ${v.vlan_id} · ${v.name || `VLAN ${v.vlan_id}`}`, labelEn: `VLAN ${v.vlan_id} · ${v.name || `VLAN ${v.vlan_id}`}` }));
    const cur = String(form.vlan_id || '');
    if (cur && !options.some(o => o.value === cur)) options.unshift({ value: cur, label: `VLAN ${cur} · 未找到当前站点记录`, labelEn: `VLAN ${cur} · not found in selected site` });
    return [{ value: '', label: scoped.length ? '请选择 VLAN' : '当前站点暂无可关联 VLAN', labelEn: scoped.length ? 'Select VLAN' : 'No VLANs available for this site' }, ...options];
  }, [form.site_id, form.vlan_id, vlanCatalog]);
  useEffect(() => {
    if (!modalOpen || tab !== 'sites' || geoCatalog) return;
    let cancelled = false; setGeoState(s => ({ ...s, loading: true, error: '' }));
    Promise.all([fetchLocalGeoData<GeoCountry[]>('countries.json'), fetchLocalGeoData<GeoState[]>('states.json')])
      .then(([countries, states]) => { if (!cancelled) setGeoCatalog({ countries, states }); })
      .catch(() => { if (!cancelled) setGeoState(s => ({ ...s, error: zh ? '全球地理数据加载失败，请刷新页面重试。' : 'Failed to load geographic data. Refresh and retry.' })); })
      .finally(() => { if (!cancelled) setGeoState(s => ({ ...s, loading: false })); });
    return () => { cancelled = true; };
  }, [geoCatalog, modalOpen, tab, zh]);
  const selectedGeoCountry = useMemo(() => {
    if (!geoCatalog || !form.country) return undefined;
    if (CHINA_LEGACY_COUNTRY_VALUES.has(String(form.country).trim())) return geoCatalog.countries.find(c => c.isoCode === 'CN');
    return geoCatalog.countries.find(c => matchesGeoValue(String(form.country), c.name, c.isoCode, countryDisplayName(c)));
  }, [form.country, geoCatalog]);
  useEffect(() => {
    const code = selectedGeoCountry?.isoCode;
    if (!modalOpen || tab !== 'sites' || !code || code in geoCityCache) return;
    let cancelled = false; setGeoState(s => ({ ...s, cityLoading: true, cityError: '' }));
    fetchLocalGeoData<GeoCity[]>(`cities/${code}.json`)
      .then(cities => { if (!cancelled) setGeoCityCache(p => ({ ...p, [code]: cities })); })
      .catch(() => { if (!cancelled) { setGeoCityCache(p => ({ ...p, [code]: [] })); setGeoState(s => ({ ...s, cityError: zh ? '该国家暂无可用城市目录，可直接手动填写。' : 'No city catalog is available for this country; enter a city manually.' })); } })
      .finally(() => { if (!cancelled) setGeoState(s => ({ ...s, cityLoading: false })); });
    return () => { cancelled = true; };
  }, [geoCityCache, modalOpen, selectedGeoCountry, tab, zh]);
  useEffect(() => {
    const code = selectedGeoCountry?.isoCode;
    if (!modalOpen || tab !== 'sites' || code !== 'CN' || code in geoDistrictCache) return;
    let cancelled = false;
    fetchLocalGeoData<GeoDistrict[]>('districts/CN.json').then(d => { if (!cancelled) setGeoDistrictCache(p => ({ ...p, CN: d })); }).catch(() => { if (!cancelled) setGeoDistrictCache(p => ({ ...p, CN: [] })); });
    return () => { cancelled = true; };
  }, [geoDistrictCache, modalOpen, selectedGeoCountry, tab]);
  const geoStates = useMemo(() => (selectedGeoCountry ? geoCatalog?.states.filter(s => s.countryCode === selectedGeoCountry.isoCode) || [] : []), [geoCatalog, selectedGeoCountry]);
  const selectedGeoState = useMemo(() => (form.state_province ? geoStates.find(s => matchesGeoValue(String(form.state_province), s.name, s.isoCode, stateDisplayName(s))) : undefined), [form.state_province, geoStates]);
  const geoCities = useMemo(() => {
    if (!selectedGeoCountry) return [];
    const all = geoCityCache[selectedGeoCountry.isoCode] || [];
    return !geoStates.length ? all : selectedGeoState ? all.filter(c => c.stateCode === selectedGeoState.isoCode) : [];
  }, [geoCityCache, geoStates, selectedGeoCountry, selectedGeoState]);
  const selectedGeoCity = useMemo(() => (form.city ? geoCities.find(c => matchesGeoValue(String(form.city), c.name, cityDisplayName(c))) : undefined), [form.city, geoCities]);
  const geoDistricts = useMemo(() => (selectedGeoCountry?.isoCode === 'CN' && selectedGeoState && selectedGeoCity ? (geoDistrictCache.CN || []).filter(d => d.stateCode === selectedGeoState.isoCode && d.cityName === selectedGeoCity.name) : []), [geoDistrictCache, selectedGeoCity, selectedGeoCountry, selectedGeoState]);
  const geoSelectOptions = useMemo(() => {
    const withCur = (opts: GeoSelectOption[], key: string) => {
      const cur = String(form[key] || '').trim();
      if (cur && !opts.some(o => o.value === cur)) {
        const m = key === 'country' ? geoCatalog?.countries.find(c => matchesGeoValue(cur, c.name, c.isoCode, countryDisplayName(c))) : undefined;
        opts.unshift({ value: cur, label: m ? countryDisplayName(m) : `${cur}（当前值）`, searchText: m?.name });
      }
      return opts;
    };
    return {
      country: withCur((geoCatalog?.countries || []).map(c => ({ value: countryDisplayName(c), label: countryDisplayName(c), searchText: `${c.name} ${c.isoCode} ${COUNTRY_PINYIN_ALIASES[c.isoCode] || ''}` })), 'country'),
      state_province: withCur(geoStates.map(s => ({ value: stateDisplayName(s), label: stateDisplayName(s), searchText: s.name })), 'state_province'),
      city: withCur(geoCities.map(c => ({ value: c.name, label: cityDisplayName(c), searchText: c.name })), 'city'),
      district: withCur(geoDistricts.map(d => ({ value: d.displayName, label: d.displayName, searchText: `${d.name} ${d.pinyin}` })), 'district'),
    };
  }, [form, geoCatalog, geoCities, geoStates, geoDistricts]);
  const buildVlanQueryParams = useCallback((q: string, extra?: Record<string, string>) => {
    const p = new URLSearchParams({ q, status: vlanStatusFilter, ...extra });
    if (vlanSiteFilter) p.set('site_id', vlanSiteFilter);
    return p;
  }, [vlanSiteFilter, vlanStatusFilter]);
  const refreshSites = useCallback((force = false) => {
    if (!force && sitesLoadedRef.current) return;
    sitesAbortRef.current?.abort();
    const controller = new AbortController();
    sitesAbortRef.current = controller;
    sitesLoadedRef.current = true;
    apiList<any>('/api/cmdb/sites', controller.signal)
      .then(d => { if (!controller.signal.aborted) setSites(dedupeSiteRows(d)); })
      .catch(() => { if (!controller.signal.aborted) sitesLoadedRef.current = false; });
  }, []);
  const refreshVrfs = useCallback((force = false) => {
    if (!force && vrfsLoadedRef.current) return;
    vrfsAbortRef.current?.abort();
    const controller = new AbortController();
    vrfsAbortRef.current = controller;
    vrfsLoadedRef.current = true;
    apiList<any>('/api/cmdb/vrfs', controller.signal)
      .then(d => { if (!controller.signal.aborted) setVrfs(d); })
      .catch(() => { if (!controller.signal.aborted) vrfsLoadedRef.current = false; });
  }, []);
  const needsSites = tab === 'devices' || tab === 'vlans' || tab === 'vlan-business' || (tab === 'sites' && Boolean(confirmDelete));
  const needsVrfs = tab === 'vlan-business';
  const load = useCallback(async () => {
    listControllerRef.current?.abort();
    const controller = new AbortController();
    listControllerRef.current = controller;
    const reqId = ++loadRequestRef.current;
    setLoading(true); setError('');
    try {
      const base = endpointFor(tab);
      if (tab === 'interfaces') {
        const p = new URLSearchParams({ has_ip: 'true', page: String(interfacePage), page_size: String(interfacePageSize) });
        if (appliedSearch.trim()) p.set('search', appliedSearch.trim());
        const pd = await apiListPage<any>(`${base}?${p}`, controller.signal);
        if (reqId !== loadRequestRef.current) return;
        setRows(pd.items);
        setInterfaceListMeta({ total: pd.total, summary: { total: Number(pd.summary.total || pd.total || 0), with_ip: Number(pd.summary.with_ip || 0), oper_up: Number(pd.summary.oper_up || 0), with_links: Number(pd.summary.with_links || 0) } });
      } else if (tab === 'vlans') {
        const pd = await apiListPage<any>(`${base}?${buildVlanQueryParams(appliedSearch.trim(), { page: String(page), page_size: String(pageSize) })}`, controller.signal);
        if (reqId !== loadRequestRef.current) return;
        setRows(pd.items);
        setVlanListMeta({ total: pd.total, page: pd.page, page_size: pd.page_size, summary: { total: Number(pd.summary.total || pd.total || 0), gateways: Number(pd.summary.gateways || 0), arp: Number(pd.summary.arp || 0), mac: Number(pd.summary.mac || 0), unbound: Number(pd.summary.unbound || 0) } });
      } else if (serverPaginatedTab) {
        const p = new URLSearchParams({ page: String(page), page_size: String(pageSize), q: appliedSearch.trim() });
        if (tab === 'vlan-business' && vlanBusinessStatusFilter) p.set('status', vlanBusinessStatusFilter);
        const pd = await apiListPage<any>(`${base}?${p}`, controller.signal);
        if (reqId !== loadRequestRef.current) return;
        setRows(tab === 'sites' ? dedupeSiteRows(pd.items) : pd.items);
        if (tab === 'vlan-business') setVlanBusinessListMeta({ total: pd.total, page: pd.page, page_size: pd.page_size });
        else setGenericListMeta({ total: pd.total, page: pd.page, page_size: pd.page_size });
      } else {
        const data = await apiList<any>(base, controller.signal);
        if (reqId !== loadRequestRef.current) return;
        setRows(data); setGenericListMeta({ total: data.length, page: 1, page_size: data.length || pageSize });
      }
    } catch (e: any) {
      if (reqId !== loadRequestRef.current || controller.signal.aborted || e?.name === 'AbortError') return;
      setError(e.message || String(e)); setRows([]);
    } finally { if (reqId === loadRequestRef.current) setLoading(false); }
  }, [tab, appliedSearch, buildVlanQueryParams, interfacePage, interfacePageSize, page, pageSize, serverPaginatedTab, vlanBusinessStatusFilter]);
  useEffect(() => { void load(); return () => listControllerRef.current?.abort(); }, [load]);
  useEffect(() => {
    if (needsSites) refreshSites(false);
  }, [needsSites, refreshSites]);
  useEffect(() => {
    if (needsVrfs) refreshVrfs(false);
  }, [needsVrfs, refreshVrfs]);
  useEffect(() => () => {
    sitesAbortRef.current?.abort();
    vrfsAbortRef.current?.abort();
  }, []);
  useEffect(() => {
    if (!modalOpen || tab !== 'vlan-business') return undefined;
    const c = new AbortController(); let active = true;
    const p = new URLSearchParams({ page: String(vlanCatalogState.page), page_size: String(VLAN_FORM_PAGE_SIZE), site_id: String(form.site_id || 'unassigned'), q: vlanCatalogState.query, status: 'all' });
    setVlanCatalogState(s => ({ ...s, loading: true, error: '' }));
    apiListPage<any>(`/api/cmdb/vlans?${p}`, c.signal)
      .then(pd => { if (active) { setVlanCatalog(pd.items); setVlanCatalogState(s => ({ ...s, total: pd.total })); } })
      .catch(err => { if (active && !c.signal.aborted && err?.name !== 'AbortError') { setVlanCatalog([]); setVlanCatalogState(s => ({ ...s, total: 0, error: err?.message || (zh ? 'VLAN 目录加载失败' : 'Could not load VLAN options') })); } })
      .finally(() => { if (active) setVlanCatalogState(s => ({ ...s, loading: false })); });
    return () => { active = false; c.abort(); };
  }, [form.site_id, modalOpen, tab, vlanCatalogState.page, vlanCatalogState.retryKey, vlanCatalogState.query, zh]);
  const vlanCatalogTotalPages = calculatePageCount(vlanCatalogState.total, VLAN_FORM_PAGE_SIZE);
  useEffect(() => { if (modalOpen && tab === 'vlan-business' && vlanCatalogState.page > vlanCatalogTotalPages) setVlanCatalogState(s => ({ ...s, page: vlanCatalogTotalPages })); }, [modalOpen, tab, vlanCatalogState.page, vlanCatalogTotalPages]);
  useEffect(() => { setPage(1); if (tab === 'interfaces') setInterfacePage(1); }, [appliedSearch]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setRows([]); setError(''); }, [tab]);
  const triggerInterfaceSync = useCallback(async (deviceIds?: string[], deviceLabel?: string) => {
    if (!canWrite || (tab !== 'interfaces' && tab !== 'devices')) return;
    setInterfaceSyncing(true); setError('');
    try {
      const payload = Array.isArray(deviceIds) && deviceIds.length > 0 ? { device_ids: deviceIds } : undefined;
      const json = await apiSend('/api/cmdb/interfaces/sync', 'POST', payload);
      const job = json.data?.job || json.data || {}, jobId = json.data?.job_id || job.job_id || job.id;
      if (!jobId) throw new Error(zh ? '接口采集任务未返回任务编号' : 'Interface collection did not return a job id');
      setInterfaceJobSummary(null); setInterfaceJobStatus({ ...job, job_id: jobId });
      setNotice(
        deviceLabel
          ? (zh ? `已启动单台接口采集（${deviceLabel}）；进度和结果会显示在本页。` : `Interface collection started for ${deviceLabel}; progress will appear here.`)
          : (zh ? `接口采集任务已启动，共 ${job.total_targets || job.targets?.length || 0} 台设备；进度和失败原因会显示在本页。` : `Interface collection started for ${job.total_targets || job.targets?.length || 0} device(s); progress and failures will appear here.`),
      );
    } catch (e: any) { setError(e.message || String(e)); setInterfaceSyncing(false); }
  }, [canWrite, tab, zh]);
  const triggerVrfSync = useCallback(async () => {
    if (!canWrite) return;
    setVrfSyncing(true); setError(''); setNotice('');
    try {
      const p = await apiRequest<any>('/api/cmdb/vrfs/sync', { method: 'POST' });
      const d = p.data || p;
      setNotice(
        zh
          ? `VRF 自动采集完成：扫描 ${d.scanned_devices || 0} 台设备，发现 ${d.discovered_vrfs || 0} 个 VRF（新增 ${d.created || 0}，补全 RD ${d.updated || 0}）。`
          : `VRF sync completed: scanned ${d.scanned_devices || 0} device(s), found ${d.discovered_vrfs || 0} VRF(s) (${d.created || 0} created, ${d.updated || 0} updated).`,
      );
      if (vrfsLoadedRef.current) refreshVrfs(true);
      await load();
    } catch (e: any) { setError(e.message || String(e)); }
    finally { setVrfSyncing(false); }
  }, [canWrite, load, refreshVrfs, zh]);
  const loadInterfaceJob = useCallback(async (jobId: string, signal: AbortSignal) => { const p = await apiRequest<any>(`/api/cmdb/interfaces/sync/${encodeURIComponent(jobId)}`, { signal }); return { ...(p.data || p), job_id: jobId }; }, []);
  useJobPolling({
    jobId: interfaceJobStatus?.job_id, enabled: tab === 'interfaces' || tab === 'devices', loadJob: loadInterfaceJob, onJob: setInterfaceJobStatus, intervalMs: 2000,
    onTerminal: useCallback(async (job: any) => {
      setInterfaceSyncing(false); setInterfaceJobSummary(job); setInterfaceJobStatus(null);
      setNotice(zh ? `接口采集已结束：成功 ${job.success_count || 0} 台，失败 ${Number(job.failed_count || 0)} 台。` : `Interface collection finished: ${job.success_count || 0} succeeded, ${Number(job.failed_count || 0)} failed.`);
      await load();
    }, [load, zh]),
    onUnauthorized: useCallback(() => { setInterfaceSyncing(false); setInterfaceJobStatus(null); setError(zh ? '登录状态已失效，请重新登录以查看采集进度。' : 'Your session expired. Sign in again to view collection progress.'); }, [zh]),
  });
  const closeVlanDetails = useCallback(() => {
    vlanDetailReqRef.current += 1; vlanDetailAbortRef.current?.abort(); vlanDetailAbortRef.current = null;
    setVlanDetailLoading(false); setVlanDetailError(null); setVlanDetailRow(null);
  }, []);
  const loadVlanDetails = useCallback(async (row: any, force = false) => {
    const selected = row?.site_id || !vlanSiteFilter ? row : { ...row, site_id: vlanSiteFilter };
    const cacheKey = vlanDetailsCacheKey(selected), vlanPk = String(row?.vlan_pk ?? row?.id ?? '').trim();
    const reqId = ++vlanDetailReqRef.current;
    vlanDetailAbortRef.current?.abort(); vlanDetailAbortRef.current = null; setVlanDetailError(null);
    const cached = !force && cacheKey ? vlanDetailCacheRef.current.get(cacheKey) : undefined;
    setVlanDetailRow({ ...selected, ...(cached || { port_detail_rows: undefined, endpoint_details: undefined, meta: undefined }) });
    if (cached) { vlanDetailCacheRef.current.delete(cacheKey); vlanDetailCacheRef.current.set(cacheKey, cached); setVlanDetailLoading(false); return; }
    if (!vlanPk) { setVlanDetailLoading(false); setVlanDetailError({ message: zh ? 'VLAN 记录缺少标识，无法加载明细。' : 'This VLAN record has no identifier, so its details cannot be loaded.' }); return; }
    const params = new URLSearchParams();
    if (String(selected?.site_id ?? '').trim()) params.set('site_id', String(selected.site_id).trim());
    if (String(selected?.device_id ?? '').trim()) params.set('device_id', String(selected.device_id).trim());
    const controller = new AbortController(); vlanDetailAbortRef.current = controller; setVlanDetailLoading(true);
    try {
      const details = await apiVlanDetails(vlanPk, params, controller.signal);
      if (controller.signal.aborted || reqId !== vlanDetailReqRef.current) return;
      if (cacheKey) {
        const cache = vlanDetailCacheRef.current; cache.delete(cacheKey); cache.set(cacheKey, details);
        if (cache.size > VLAN_DETAIL_CACHE_LIMIT) { const oldest = cache.keys().next().value; if (oldest) cache.delete(oldest); }
      }
      setVlanDetailRow((cur: any) => (cur && vlanDetailsCacheKey(cur) === cacheKey ? { ...cur, ...details } : cur));
    } catch (e: any) {
      if (!controller.signal.aborted && reqId === vlanDetailReqRef.current && e?.name !== 'AbortError') setVlanDetailError({ message: e?.message || String(e), status: e?.status });
    } finally { if (reqId === vlanDetailReqRef.current) { vlanDetailAbortRef.current = null; setVlanDetailLoading(false); } }
  }, [vlanSiteFilter, zh]);
  const openInterfaceProfile = (row: any) => {
    if (!canEditInterfaceProfile) return;
    const profile = interfaceMonitoringProfile(row);
    setInterfaceProfileModal({ row, profile });
    setInterfaceProfileForm({ interface_role: profile.interface_role, utilization_warn_pct: String(profile.utilization_warn_pct), utilization_high_pct: String(profile.utilization_high_pct), utilization_critical_pct: String(profile.utilization_critical_pct) });
    setInterfaceProfileFieldErrors({}); setInterfaceProfileError('');
  };
  const submitInterfaceProfile = async () => {
    if (!interfaceProfileModal || interfaceProfileSaving) return;
    setInterfaceProfileError('');
    const interfaceId = String(interfaceProfileModal.row?.id || '').trim();
    const [warn, high, critical] = [Number(interfaceProfileForm.utilization_warn_pct), Number(interfaceProfileForm.utilization_high_pct), Number(interfaceProfileForm.utilization_critical_pct)];
    const errs: Record<string, string> = {};
    if (!interfaceId) errs.form = zh ? '当前接口缺少唯一标识，无法保存监控配置。' : 'This interface has no stable identifier and cannot be configured.';
    if (!INTERFACE_ROLE_OPTIONS.some(o => o.value === interfaceProfileForm.interface_role)) errs.interface_role = zh ? '请选择有效的接口角色。' : 'Choose a valid interface role.';
    if (!Number.isFinite(warn) || warn < 0 || warn > 100) errs.utilization_warn_pct = zh ? '预警阈值必须在 0 到 100 之间。' : 'Warning threshold must be between 0 and 100.';
    if (!Number.isFinite(high) || high < 0 || high > 100) errs.utilization_high_pct = zh ? '高位阈值必须在 0 到 100 之间。' : 'High threshold must be between 0 and 100.';
    if (!Number.isFinite(critical) || critical < 0 || critical > 100) errs.utilization_critical_pct = zh ? '严重阈值必须在 0 到 100 之间。' : 'Critical threshold must be between 0 and 100.';
    if (!errs.utilization_warn_pct && !errs.utilization_high_pct && !errs.utilization_critical_pct && !(warn < high && high < critical)) {
      errs.utilization_warn_pct = errs.utilization_high_pct = errs.utilization_critical_pct = zh ? '阈值必须满足 0 ≤ 预警 < 高位 < 严重 ≤ 100。' : 'Thresholds must satisfy 0 ≤ warning < high < critical ≤ 100.';
    }
    setInterfaceProfileFieldErrors(errs);
    if (Object.keys(errs).length) return;
    const payload = { interface_role: interfaceProfileForm.interface_role, utilization_warn_pct: warn, utilization_high_pct: high, utilization_critical_pct: critical };
    setInterfaceProfileSaving(true);
    try {
      await apiSend(`/api/cmdb/interfaces/${encodeURIComponent(interfaceId)}/monitoring-profile`, 'PATCH', payload);
      setRows(prev => prev.map(r => (String(r.id || '') === interfaceId ? { ...r, ...payload, monitoring_profile: payload } : r)));
      setInterfaceProfileModal(null); setNotice(zh ? '接口监控角色与利用率阈值已保存。' : 'Interface monitoring role and utilization thresholds saved.');
      await load();
    } catch (e: any) { setInterfaceProfileError(e.message || String(e)); }
    finally { setInterfaceProfileSaving(false); }
  };
  const downloadSiteImportTemplate = useCallback(async () => {
    const XLSX = await import('xlsx');
    const ws = XLSX.utils.aoa_to_sheet([SITE_IMPORT_COLUMNS.map(c => c.header), SITE_IMPORT_COLUMNS.map(c => c.sample)]);
    ws['!cols'] = SITE_IMPORT_COLUMNS.map(c => ({ wch: Math.max(14, c.header.length + 6) }));
    const guide = XLSX.utils.aoa_to_sheet([['字段', '英文别名', '是否必填', '填写说明'], ...SITE_IMPORT_COLUMNS.map(c => [c.header, c.headerEn, c.required ? '是' : '否', c.key === 'status' ? '可选值：active、planned、staging、decommissioned、offline；留空默认为 active' : (c.required ? '不能为空；字段格式与站点新建表单一致' : '可留空')])]);
    guide['!cols'] = [{ wch: 18 }, { wch: 22 }, { wch: 12 }, { wch: 72 }];
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, ws, '站点数据'); XLSX.utils.book_append_sheet(wb, guide, '填写说明');
    XLSX.writeFile(wb, `site_import_template_${new Date().toISOString().slice(0, 10)}.xlsx`);
    setNotice(zh ? '站点导入模板已下载' : 'Site import template downloaded');
  }, [zh]);
  const handleSiteImportFile = useCallback(async (file?: File) => {
    if (!file) return;
    setSiteImport({ open: true, fileName: file.name, rows: [], errors: [], importing: false });
    try {
      const XLSX = await import('xlsx');
      const wb = XLSX.read(await file.arrayBuffer(), { type: 'array' });
      const sheet = wb.Sheets[wb.SheetNames[0]];
      if (!sheet) throw new Error('导入文件没有可读取的工作表');
      const normalizedRows: SiteImportRow[] = [], errors: SiteImportError[] = [], seen = new Set<string>();
      XLSX.utils.sheet_to_json<Record<string, unknown>>(sheet, { defval: '' }).forEach((raw, idx) => {
        const row = idx + 2, norm: SiteImportRow = {};
        Object.entries(raw).forEach(([rk, v]) => { const k = SITE_IMPORT_HEADER_ALIASES[String(rk).replace(/^\uFEFF/, '').trim()]; if (k) norm[k] = String(v ?? '').trim(); });
        if (!Object.values(norm).some(Boolean)) return;
        norm.timezone ||= 'Asia/Shanghai'; norm.status ||= 'active';
        SITE_IMPORT_COLUMNS.filter(c => c.required).forEach(c => { if (!norm[c.key]) errors.push({ row, message: `${c.header}不能为空` }); });
        const nk = norm.site_name?.toLocaleLowerCase();
        if (nk) { if (seen.has(nk)) errors.push({ row, message: '站点名称在导入文件中重复' }); seen.add(nk); }
        if (norm.contact_email && !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(norm.contact_email)) errors.push({ row, message: '联系邮箱格式不正确' });
        if (norm.contact_phone && !/^\+?[0-9][0-9\s().-]{5,31}$/.test(norm.contact_phone)) errors.push({ row, message: '联系电话格式不正确' });
        if (!SITE_STATUS_OPTS.some(o => o.value === norm.status)) errors.push({ row, message: '状态必须是 active、planned、staging、decommissioned 或 offline' });
        normalizedRows.push(norm);
      });
      if (!normalizedRows.length && !errors.length) errors.push({ row: 1, message: '文件中没有可导入的站点数据' });
      setSiteImport(s => ({ ...s, rows: normalizedRows, errors }));
    } catch (e: any) { setSiteImport(s => ({ ...s, errors: [{ row: 1, message: e.message || '无法读取导入文件' }] })); }
    finally { if (siteImportInputRef.current) siteImportInputRef.current.value = ''; }
  }, []);
  const importSiteRows = useCallback(async () => {
    if (!canWrite || siteImport.importing || !siteImport.rows.length || siteImport.errors.length) return;
    setSiteImport(s => ({ ...s, importing: true })); setError('');
    try {
      const res = (await apiSend('/api/cmdb/sites/import', 'POST', { rows: siteImport.rows })).data || {};
      if (Number(res.failed || 0) > 0) {
        setSiteImport(s => ({ ...s, errors: (res.errors || []).map((i: any) => ({ row: Number(i.row || 0), message: String(i.message || '导入失败') })) }));
        if (Number(res.imported || 0) > 0) { if (sitesLoadedRef.current) refreshSites(true); await load(); }
        return;
      }
      setSiteImport({ open: false, fileName: '', rows: [], errors: [], importing: false }); restoreFocus(siteImportTriggerRef);
      setNotice(zh ? `已成功导入 ${res.imported || siteImport.rows.length} 个站点` : `Imported ${res.imported || siteImport.rows.length} site(s)`);
      if (sitesLoadedRef.current) refreshSites(true);
      await load();
    } catch (e: any) { setError(e.message || String(e)); }
    finally { setSiteImport(s => ({ ...s, importing: false })); }
  }, [canWrite, load, refreshSites, siteImport.errors.length, siteImport.importing, siteImport.rows, zh]);
  const downloadCredentialImportTemplate = useCallback(async () => {
    if (credTransferBusy.template) return;
    setCredTransferBusy(s => ({ ...s, template: true })); setError(''); setNotice('');
    try {
      let res = await fetch('/api/credentials/import-template', { headers: requestHeaders() });
      if (!res.ok) { const p = await res.json().catch(() => ({})); throw new Error(formatErrorDetail(p.detail || p.message)); }
      if (res.headers.get('X-Credential-Template-Version') !== '2') {
        res = await fetch('/templates/credential_import_template.xlsx?v=2', { cache: 'no-store' });
        if (!res.ok) throw new Error(zh ? '无法读取凭据导入模板' : 'Unable to read the credential import template');
      }
      const url = URL.createObjectURL(await res.blob());
      const a = Object.assign(document.createElement('a'), { href: url, download: 'credential_import_template.xlsx' });
      document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    } catch (e: any) { setError(e.message || String(e)); }
    finally { setCredTransferBusy(s => ({ ...s, template: false })); }
  }, [credTransferBusy.template, zh]);
  const exportCredentialInventory = useCallback(async () => {
    if (credTransferBusy.exporting) return;
    setCredTransferBusy(s => ({ ...s, exporting: true })); setError('');
    try {
      const XLSX = await import('xlsx'), wb = XLSX.utils.book_new();
      CREDENTIAL_SHEET_DEFS.forEach(sheet => {
        const list = rows.filter(r => (sheet.key === 'snmp' ? String(r.credential_type || '').toLowerCase().startsWith('snmp') : !String(r.credential_type || '').toLowerCase().startsWith('snmp')));
        const ws = XLSX.utils.aoa_to_sheet([sheet.columns.map(c => c.label), ...list.map(r => sheet.columns.map(c => (CREDENTIAL_SECRET_FIELDS.has(c.key) ? '' : (r[c.key] ?? ''))))]);
        ws['!cols'] = sheet.columns.map(c => ({ wch: Math.max(18, c.key.length + 6) }));
        XLSX.utils.book_append_sheet(wb, ws, sheet.name);
      });
      XLSX.writeFile(wb, `credentials_export_${new Date().toISOString().slice(0, 10)}.xlsx`);
      setNotice(zh ? '凭据已导出，SSH 和 SNMP 已分为两个 Sheet，所有秘密字段为空' : 'Credentials exported into separate SSH and SNMP sheets with all secret fields blank');
    } catch (e: any) { setError(e.message || String(e)); }
    finally { setCredTransferBusy(s => ({ ...s, exporting: false })); }
  }, [credTransferBusy.exporting, rows, zh]);
  const handleCredentialImportFile = useCallback(async (file?: File) => {
    if (!file) return;
    setCredImport({ open: true, fileName: file.name, rows: [], errors: [], importing: false });
    try {
      const XLSX = await import('xlsx'), wb = XLSX.read(await file.arrayBuffer(), { type: 'array' });
      const sheetInputs = wb.SheetNames.map(name => ({ name, rows: XLSX.utils.sheet_to_json<Record<string, unknown>>(wb.Sheets[name], { defval: '' }) })).filter(i => i.rows.length > 0);
      if (!sheetInputs.length) throw new Error('导入文件没有可读取的工作表或数据');
      const normalizedRows: CredentialImportRow[] = [], errors: CredentialImportError[] = [];
      const existingNames = new Set(rows.map(r => String(r.credential_name || '').trim().toLocaleLowerCase()).filter(Boolean)), seenNames = new Set<string>();
      const normH = (v: unknown) => String(v ?? '').replace(/^\uFEFF/, '').trim().toLocaleLowerCase();
      sheetInputs.forEach(si => {
        const firstKeys = Object.keys(si.rows[0] || {}).map(normH);
        const def = /snmp/i.test(si.name) ? CREDENTIAL_SHEET_DEFS[1] : /ssh/i.test(si.name) ? CREDENTIAL_SHEET_DEFS[0] : firstKeys.some(k => ['snmp_community', 'snmp_server', 'snmp community', 'snmp server', 'snmp 团体字', 'snmp 服务器地址'].includes(k)) ? CREDENTIAL_SHEET_DEFS[1] : CREDENTIAL_SHEET_DEFS[0];
        const aliases = new Map<string, string>();
        def.columns.forEach(c => [c.key, c.label, c.labelEn].forEach(a => aliases.set(normH(a), c.key)));
        si.rows.forEach((raw, idx) => {
          const row = idx + 2, values: Record<string, string> = {};
          Object.entries(raw).forEach(([rk, v]) => { const k = aliases.get(normH(rk)); if (k) values[k] = String(v ?? ''); });
          if (!Object.values(values).some(v => v.trim())) return;
          values.credential_name = String(values.credential_name || '').trim();
          values.credential_type = String(values.credential_type || def.defaultType).trim().toLowerCase();
          if ('username' in values) values.username = values.username.trim();
          if ('account_role' in values) { const rr = (values.account_role || 'normal').trim(); values.account_role = CREDENTIAL_ROLE_VALUE_ALIASES[rr] || CREDENTIAL_ROLE_VALUE_ALIASES[rr.toLowerCase()] || rr.toLowerCase(); }
          if ('snmp_server' in values) values.snmp_server = values.snmp_server.trim();
          if (!values.credential_name) errors.push({ sheet: def.name, row, message: '凭据名称不能为空' });
          if (!def.allowedTypes.includes(values.credential_type)) errors.push({ sheet: def.name, row, message: `${def.name} Sheet 的凭据类型必须是 ${def.allowedTypes.join('、')}` });
          if (def.key === 'ssh' && values.account_role && !CRED_ROLE_OPTS.some(o => o.value === values.account_role)) errors.push({ sheet: def.name, row, message: '账号角色必须是普通账号、特权账号、通用账号或未指定' });
          const nk = values.credential_name.toLocaleLowerCase();
          if (nk && (existingNames.has(nk) || seenNames.has(nk))) errors.push({ sheet: def.name, row, message: '凭据名称已存在或在导入文件中重复' });
          if (nk) seenNames.add(nk);
          if (def.key === 'snmp' && values.credential_type === 'snmpv2' && !String(values.snmp_community || '').trim()) errors.push({ sheet: def.name, row, message: 'snmpv2 必须填写 SNMP Community' });
          normalizedRows.push({ sheet: def.key, sheetName: def.name, row, values });
        });
      });
      if (!normalizedRows.length && !errors.length) errors.push({ sheet: '文件', row: 1, message: '文件中没有可导入的凭据数据' });
      setCredImport(s => ({ ...s, rows: normalizedRows, errors }));
    } catch (e: any) { setCredImport(s => ({ ...s, errors: [{ sheet: '文件', row: 1, message: e.message || '无法读取导入文件' }] })); }
    finally { if (credentialImportInputRef.current) credentialImportInputRef.current.value = ''; }
  }, [rows]);
  const importCredentialRows = useCallback(async () => {
    if (!canWrite || credImport.importing || !credImport.rows.length || credImport.errors.length) return;
    setCredImport(s => ({ ...s, importing: true })); setError('');
    const failed: CredentialImportError[] = []; let imported = 0;
    try {
      for (const item of credImport.rows) {
        try { await apiSend('/api/credentials', 'POST', item.values); imported += 1; }
        catch (e: any) { failed.push({ sheet: item.sheetName, row: item.row, message: e.message || '导入失败' }); }
      }
      if (imported > 0) await load();
      if (failed.length) { setCredImport(s => ({ ...s, errors: failed })); setNotice(zh ? `已导入 ${imported} 条，${failed.length} 条失败，请检查错误信息` : `${imported} imported, ${failed.length} failed. Check the errors.`); return; }
      setCredImport({ open: false, fileName: '', rows: [], errors: [], importing: false }); restoreFocus(credentialImportTriggerRef);
      setNotice(zh ? `已成功导入 ${imported} 条凭据` : `Imported ${imported} credential(s)`);
    } catch (e: any) { setError(e.message || String(e)); }
    finally { setCredImport(s => ({ ...s, importing: false })); }
  }, [canWrite, credImport.errors.length, credImport.importing, credImport.rows, load, zh]);
  const visibleFormFields = useMemo(() => FIELD_DEFS[tab].filter(fd => !fd.hideInForm
    && (!fd.hideInCreate || Boolean(editing))
    && !(tab === 'credentials' && fd.ciscoOnly && !showCiscoEnablePasswordField)
    && !(tab === 'credentials' && form.credential_type === 'snmpv2' && ['username', 'account_role', 'old_password', 'old_enable_password', 'password', 'enable_password'].includes(fd.key))
    && !(tab === 'credentials' && !String(form.credential_type || '').startsWith('snmp') && ['snmp_community', 'snmp_server'].includes(fd.key))), [editing, form.credential_type, showCiscoEnablePasswordField, tab]);
  const openCreate = () => {
    if (isReadOnlyTab || !canWrite) return;
    const defaults: Record<string, any> = {};
    FIELD_DEFS[tab].forEach(f => { if (!f.hideInForm && !f.hideInCreate) defaults[f.key] = f.type === 'select' && f.options?.length ? f.options[0].value : f.key === 'timezone' ? 'Asia/Shanghai' : ''; });
    setForm(tab === 'credentials' ? { ...defaults, enable_password_enabled: false } : defaults);
    setEditing(null); setError(''); setNotice(''); setFieldErrors({}); setVisiblePasswordFields({});
    if (tab === 'vlan-business') setVlanCatalogState(s => ({ ...s, searchInput: '', query: '', page: 1, error: '' }));
    setModalOpen(true);
  };
  const openEdit = (row: any) => {
    if (isReadOnlyTab || !canWrite) return;
    const f: Record<string, any> = {};
    FIELD_DEFS[tab].forEach(fd => {
      if (!fd.hideInForm) f[fd.key] = fd.secretFlag ? '' : (tab === 'sites' && fd.key === 'country' && CHINA_LEGACY_COUNTRY_VALUES.has(String(row[fd.key] ?? '').trim()) ? '中国' : (row[fd.key] ?? ''));
    });
    if (tab === 'credentials') f.enable_password_enabled = Boolean(row.enable_password_supported || row.has_enable_password);
    if (tab === 'vlan-business') { const q = String(row.vlan_id || ''); setVlanCatalogState(s => ({ ...s, searchInput: q, query: q, page: 1, error: '' })); }
    setForm(f); setEditing(row); setError(''); setNotice(''); setFieldErrors({}); setVisiblePasswordFields({}); setModalOpen(true);
  };
  const submit = async () => {
    if (isReadOnlyTab || !canWrite || savingRef.current) return;
    setError(''); setNotice(''); setFieldErrors({});
    for (const fd of visibleFormFields) {
      if (tab === 'sites' && SITE_CONTACT_FIELDS.includes(fd.key as SiteContactField)) continue;
      if (fd.required && !editing && String(form[fd.key] ?? '').trim() === '') { setError(zh ? `请填写「${fd.label}」` : `${fd.labelEn} is required`); return; }
    }
    if (tab === 'sites') {
      const rule = phoneRuleForCountry(selectedGeoCountry?.isoCode), errs: Record<string, string> = {};
      SITE_CONTACT_FIELDS.forEach(f => { const val = String(form[f] ?? '').trim(); if (!editing || String(editing[f] ?? '').trim() !== val) { const msg = siteContactError(f, val, true, zh, rule); if (msg) errs[f] = msg; } });
      if (Object.keys(errs).length) { setFieldErrors(p => ({ ...p, ...errs })); return; }
    }
    if (tab === 'credentials' && form.credential_type === 'snmpv2' && !editing && !String(form.snmp_community || '').trim()) {
      setError(zh ? 'SNMPv2 凭据必须填写 SNMP Community' : 'SNMPv2 credentials require an SNMP Community'); return;
    }
    const payload: Record<string, any> = {};
    visibleFormFields.forEach(fd => {
      let v = form[fd.key];
      if (editing && tab === 'sites' && SITE_CONTACT_FIELDS.includes(fd.key as SiteContactField) && String(editing[fd.key] ?? '').trim() === String(v ?? '').trim()) return;
      if (fd.type === 'number') v = v === '' ? undefined : Number(v);
      if (fd.secretFlag && editing && (v === '' || v == null)) return;
      if (editing && !fd.secretFlag && String(editing[fd.key] ?? '').trim() === String(v ?? '').trim()) return;
      if (fd.key === 'site_id' && v === '') { payload[fd.key] = tab === 'vlan-business' ? '' : null; return; }
      if (fd.key === 'vrf_id' && v === '') { payload[fd.key] = ''; return; }
      if (v !== undefined) payload[fd.key] = v;
    });
    savingRef.current = true;
    setSaving(true);
    try {
      const res = editing ? await apiSend(endpointFor(tab, editing.id), 'PUT', payload) : await apiSend(endpointFor(tab), 'POST', payload);
      setModalOpen(false);
      if (tab === 'credentials' && res?.job_id) {
        setCredentialJobStatus({ job_id: res.job_id, status: 'queued', total_targets: res.device_count || 0 });
        setCredentialJobDetailsOpen(true);
        setNotice(zh ? `密码同步任务已创建：${res.job_id}，正在处理 ${res.device_count || 0} 台设备。凭据中心将在全部设备验证成功后更新。` : `Password sync job ${res.job_id} started for ${res.device_count || 0} devices. The vault updates after all devices verify successfully.`);
      }
      if (tab === 'sites' && sitesLoadedRef.current) refreshSites(true);
      if (tab === 'vrfs' && vrfsLoadedRef.current) refreshVrfs(true);
      await load();
    } catch (e: any) {
      const msg = e.message || String(e), display = tab === 'credentials' ? humanizeCredentialError(msg, zh) : msg;
      const cf = tab === 'sites' ? SITE_CONTACT_FIELDS.find(f => msg.includes(f)) : undefined;
      if (cf) setFieldErrors(p => ({ ...p, [cf]: msg }));
      else {
        if (tab === 'credentials') { const k = /old_enable_password/i.test(msg) ? 'old_enable_password' : /old_password/i.test(msg) ? 'old_password' : ''; if (k) setFieldErrors(p => ({ ...p, [k]: display })); }
        setError(display);
      }
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };
  const doDelete = async () => {
    if (isReadOnlyTab || !canDelete || !confirmDelete || deletingRef.current) return;
    deletingRef.current = true;
    setDeleting(true);
    setError('');
    setDeleteError('');
    try {
      let url = endpointFor(tab, confirmDelete.id);
      if (tab === 'sites' && siteReplacementId) url += `?replacement_site_id=${encodeURIComponent(siteReplacementId)}`;
      await apiSend(url, 'DELETE');
      setConfirmDelete(null); setSiteReplacementId(''); setDeleteError('');
      if (tab === 'sites' && sitesLoadedRef.current) refreshSites(true);
      if (tab === 'vrfs' && vrfsLoadedRef.current) refreshVrfs(true);
      await load();
    } catch (e: any) {
      const msg = e.message || String(e);
      setDeleteError(msg);
      setError(msg);
    } finally {
      deletingRef.current = false;
      setDeleting(false);
    }
  };
  const submitBindingChange = async () => {
    if (!bindingModal || bindingSaving || !isAdministrator) return;
    if (bindingAction === 'replace' && !replacementCredentialId) {
      setBindingError(zh ? '请选择替换凭据' : 'Select a replacement credential');
      return;
    }
    setBindingSaving(true); setBindingError(''); setError('');
    try {
      await apiSend(`/api/credentials/${encodeURIComponent(bindingModal.credentialId)}/bindings/${encodeURIComponent(bindingModal.deviceId)}`, 'POST', { action: bindingAction, replacement_credential_id: bindingAction === 'replace' ? replacementCredentialId : undefined });
      setBindingModal(null); setBindingError('');
      setNotice(bindingAction === 'replace' ? (zh ? '设备凭据已替换，原凭据已保留。' : 'Device credential binding replaced; the original credential was kept.') : (zh ? '设备已解除绑定，将按独立设备凭据管理。' : 'Device unbound; it will use independent device credential management.'));
      setOpenDevicePopoverId(null);
      setCredentialDeviceDetails(p => { const n = { ...p }; delete n[bindingModal.credentialId]; return n; });
      if (deviceListModal?.credentialId === bindingModal.credentialId) setDeviceListState(s => ({ ...s, reloadKey: s.reloadKey + 1 }));
      await load();
    } catch (e: any) {
      const msg = e.message || String(e);
      setBindingError(msg);
      setError(msg);
    }
    finally { setBindingSaving(false); }
  };
  const { revealedSecret, loadingKey: secretLoadingKey, copied: secretCopied, revealSecret, copySecret } = useCredentialSecretReveal({
    enabled: tab === 'credentials' && isAdministrator, autoHideMs: 30000, onError: useCallback((m: string) => setError(m), []),
  });
  const getCredTypeLabel = (t: string) => (CRED_TYPE_LABELS[t] ? CRED_TYPE_LABELS[t][zh ? 0 : 1] : t);
  const getAccountRoleLabel = (r: string) => (ACCOUNT_ROLE_META[r] || ACCOUNT_ROLE_META.login)[zh ? 'zh' : 'en'];
  const credentialStats = useMemo(() => {
    if (tab !== 'credentials') return { total: 0, ssh: 0, snmp: 0, unbound: 0 };
    let ssh = 0, snmp = 0, unbound = 0;
    for (const r of rows) {
      if (String(r.credential_type || '').toLowerCase().startsWith('snmp')) snmp += 1; else ssh += 1;
      if (Number(r.device_count ?? (Array.isArray(r.devices) ? r.devices.length : 0)) <= 0) unbound += 1;
    }
    return { total: rows.length, ssh, snmp, unbound };
  }, [rows, tab]);
  const interfaceStats = useMemo(() => {
    if (tab !== 'interfaces') return { total: 0, withIp: 0, operUp: 0, withLinks: 0 };
    if (interfaceListMeta.total > 0) return { total: interfaceListMeta.summary.total || interfaceListMeta.total, withIp: interfaceListMeta.summary.with_ip || 0, operUp: interfaceListMeta.summary.oper_up || 0, withLinks: interfaceListMeta.summary.with_links || 0 };
    return { total: rows.length, withIp: rows.filter(r => r.interface_ip || Number(r.ip_count || 0) > 0).length, operUp: rows.filter(r => r.oper_status === 'up').length, withLinks: rows.filter(r => Number(r.link_count || 0) > 0).length };
  }, [interfaceListMeta, rows, tab]);
  const filteredRows = useMemo(() => {
    if (serverPaginatedTab) return rows;
    let list = rows;
    if (tab === 'credentials' && credentialFilter !== 'all') {
      list = list.filter(r => {
        const isSnmp = String(r.credential_type || '').toLowerCase().startsWith('snmp');
        const cnt = Number(r.device_count ?? (Array.isArray(r.devices) ? r.devices.length : 0));
        return credentialFilter === 'ssh' ? !isSnmp : credentialFilter === 'snmp' ? isSnmp : cnt <= 0;
      });
    }
    if (!search.trim()) return list;
    const q = search.toLowerCase();
    return list.filter(r => FIELD_DEFS[tab].some(c => r[c.key] != null && r[c.key] !== '' && String(r[c.key]).toLowerCase().includes(q)));
  }, [rows, tab, search, serverPaginatedTab, credentialFilter]);
  const totalForTab = tab === 'vlans' ? vlanListMeta.total : tab === 'vlan-business' ? vlanBusinessListMeta.total : (tab === 'sites' || tab === 'vrfs') ? genericListMeta.total : filteredRows.length;
  const totalPages = calculatePageCount(totalForTab, pageSize);
  useEffect(() => { if (page > totalPages) setPage(totalPages); }, [page, totalPages]);
  const visibleRows = useMemo(() => (tab === 'interfaces' || serverPaginatedTab ? rows : filteredRows.slice((page - 1) * pageSize, page * pageSize)), [filteredRows, page, pageSize, rows, serverPaginatedTab, tab]);
  const formatSiteGeoCell = (row: any, key: string): string => {
    const val = String(row[key] || '').trim();
    if (!val) return '';
    const lookupGeo = <T,>(map: Map<string, T>, raw: string): T | undefined => (
      map.get(raw.trim().toLowerCase()) || map.get(normalizeAdminGeoName(raw))
    );
    if (key === 'country') {
      const c = lookupGeo(geoLookupMaps.countryMap, val);
      return c ? countryDisplayName(c) : val;
    }
    if (!CHINA_LEGACY_COUNTRY_VALUES.has(String(row.country || '').trim())) return val;
    if (key === 'state_province') {
      const s = lookupGeo(geoLookupMaps.cnStateMap, val);
      return s ? stateDisplayName(s) : val;
    }
    const s = lookupGeo(geoLookupMaps.cnStateMap, String(row.state_province || ''));
    return cityDisplayName({ name: val, stateCode: s?.isoCode || '', countryCode: 'CN' });
  };
  const renderCell = (row: any, fd: FieldDef): React.ReactNode => {
    if (fd.key === 'created_at' || fd.key === 'updated_at' || fd.key === 'last_discovered_at') {
      const f = formatDateCell(row[fd.key], zh);
      return f ? <span className="whitespace-nowrap text-xs">{f}</span> : <span className="text-black/30 dark:text-white/30">—</span>;
    }
    if ((tab === 'devices' && fd.key === 'hostname') || (tab === 'interfaces' && fd.key === 'device_hostname')) {
      const val = tab === 'devices' ? (row.hostname || row.ip_address || <span data-export-ignore>{row.id}</span>) : (row.device_hostname || row.device_ip || <span data-export-ignore>{row.device_id}</span>);
      return <button onClick={() => navigate('/assets/network-devices')} className="inline-flex items-center gap-1.5 text-sm font-semibold text-cyan-700 hover:text-cyan-900 dark:text-cyan-400" title={zh ? '查看设备资产' : 'Open device inventory'}><Server size={13} />{val}</button>;
    }
    if (tab === 'interfaces' && fd.key === 'description') {
      const v = interfaceDescription(row);
      return !v || ['—', '--', '-', 'n/a', 'none', 'null'].includes(v.toLowerCase()) ? <span className="text-black/30 dark:text-white/30">—</span> : <span className="inline-block max-w-[15rem] truncate text-sm font-medium text-black/75 dark:text-white/85" title={v}>{v}</span>;
    }
    if (['interface_count', 'ip_count', 'link_count', 'device_count', 'port_count', 'mac_count', 'arp_count', 'prefix_count', 'undocumented_port_count'].includes(fd.key)) {
      const count = Number(row[fd.key] || 0);
      return <span className={`inline-flex min-w-8 justify-center rounded-full border px-2 py-0.5 text-xs font-semibold ${fd.key === 'undocumented_port_count' && count > 0 ? 'border-amber-200 bg-amber-50 text-amber-700' : 'border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300'}`}>{count}</span>;
    }
    if (fd.key === 'devices') {
      const devList = row.devices || [];
      const cid = String(row.id || ''), total = Number(row.device_count ?? credentialDeviceDetails[cid]?.length ?? devList.length);
      if (!devList.length && total <= 0) return <span className="text-xs text-slate-400">{zh ? '未绑定' : 'Unbound'}</span>;
      const isOpen = openDevicePopoverId === cid, fullList = credentialDeviceDetails[cid], list = fullList || devList;
      const toggle = async (e: React.MouseEvent<HTMLButtonElement>) => {
        if (total > CREDENTIAL_POPOVER_LIMIT) {
          setOpenDevicePopover(null);
          setDeviceListState({ items: [], total, page: 1, qInput: '', q: '', loading: true, error: '', reloadKey: 0 });
          setDeviceListModal({ credentialId: cid, credentialName: String(row.credential_name || cid) });
          return;
        }
        if (isOpen) { setOpenDevicePopover(null); return; }
        const r = e.currentTarget.getBoundingClientRect();
        setOpenDevicePopover({ id: cid, rect: { top: r.top, bottom: r.bottom, left: r.left, right: r.right } });
        if (fullList || !row.devices_truncated) return;
        setCredentialDeviceLoading(p => ({ ...p, [cid]: true }));
        try { const p = await apiList<any>(`/api/credentials/${encodeURIComponent(cid)}`); setCredentialDeviceDetails(prev => ({ ...prev, [cid]: (p as any)?.devices || [] })); }
        catch (err: any) { setError(err.message || String(err)); setOpenDevicePopover(null); }
        finally { setCredentialDeviceLoading(p => ({ ...p, [cid]: false })); }
      };
      const anchor = isOpen ? openDevicePopover?.rect : null;
      const panelWidth = 256;
      const openUpward = anchor ? (window.innerHeight - anchor.bottom < 220 && anchor.top > 220) : false;
      const panelStyle: React.CSSProperties | undefined = anchor ? {
        position: 'fixed',
        width: panelWidth,
        left: Math.min(Math.max(8, anchor.left), Math.max(8, window.innerWidth - panelWidth - 8)),
        ...(openUpward ? { bottom: window.innerHeight - anchor.top + 6 } : { top: anchor.bottom + 6 }),
        zIndex: 1200,
      } : undefined;
      return (
        <div className="inline-block" data-cred-device-popover>
          <button
            type="button"
            onClick={(e) => void toggle(e)}
            aria-expanded={isOpen}
            className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            <Server size={12} className="text-slate-400" />
            <span>{zh ? `${total} 台设备` : `${total} ${total === 1 ? 'device' : 'devices'}`}</span>
            {isOpen ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
          </button>
          {isOpen && panelStyle && createPortal(
            <div
              role="region"
              aria-label={zh ? '关联设备列表' : 'Associated devices'}
              data-cred-device-popover
              data-cred-device-popover-panel
              style={panelStyle}
              className="max-h-64 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-xl dark:border-slate-700 dark:bg-slate-900"
            >
              {credentialDeviceLoading[cid] ? (
                <div className="flex items-center justify-center gap-2 py-4 text-xs text-slate-400"><RefreshCw size={12} className="animate-spin" />{zh ? '加载中…' : 'Loading…'}</div>
              ) : list.map((d: any) => {
                const isSnmp = d.binding_role === 'snmp', isPriv = d.binding_role === 'admin', canManage = !isSnmp && isAdministrator;
                const roleHint = isSnmp ? 'SNMP' : isPriv ? (zh ? '特权账号' : 'Privileged') : (zh ? '普通账号' : 'Normal');
                return (
                  <button
                    key={d.id}
                    type="button"
                    onClick={() => {
                      setOpenDevicePopover(null);
                      if (canManage) {
                        setBindingModal({ credentialId: cid, credentialName: String(row.credential_name || cid), deviceId: String(d.id || ''), deviceName: String(d.hostname || d.ip_address || d.id || ''), bindingRole: isPriv ? 'admin' : 'normal' });
                        setBindingAction('replace');
                        setBindingError('');
                        setReplacementCredentialId('');
                      } else {
                        navigate('/assets/network-devices');
                      }
                    }}
                    title={canManage ? `${d.hostname || d.ip_address} (${roleHint}) · ${zh ? '点击替换或解绑' : 'Click to replace or unbind'}` : `${d.hostname || d.ip_address} (${roleHint})`}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-slate-700 hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:bg-slate-800"
                  >
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${isSnmp ? 'bg-violet-500' : isPriv ? 'bg-rose-500' : 'bg-sky-500'}`} />
                    <span className="truncate">{d.hostname || d.ip_address || d.id}</span>
                  </button>
                );
              })}
            </div>,
            document.body,
          )}
        </div>
      );
    }
    if (fd.secretFlag) {
      if (!row[fd.secretFlag]) return <span className="text-black/30 dark:text-white/30">—</span>;
      const type = fd.secretFlag === 'has_enable_password' ? 'enable_password' : 'password', cid = String(row.id || '');
      const revealed = revealedSecret?.id === cid && revealedSecret.type === type;
      return (
        <div className="flex items-center gap-1.5">
          <span className="inline-flex items-center gap-1 rounded border border-emerald-100 bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700"><span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />{zh ? '已配置' : 'Configured'}</span>
          {tab === 'credentials' && isAdministrator && (
            <>
              <ActionIconButton icon={secretLoadingKey === `${cid}:${type}` ? RefreshCw : revealed ? EyeOff : Eye} label={revealed ? (zh ? '隐藏密码' : 'Hide secret') : (zh ? '查看凭据密码' : 'Reveal credential secret')} variant={revealed ? 'accent' : 'default'} size="xs" iconClassName={secretLoadingKey === `${cid}:${type}` ? 'animate-spin' : undefined} onClick={() => void revealSecret(cid, type)} />
              {revealed && <ActionIconButton icon={secretCopied ? Check : Copy} label={zh ? '复制并记录审计' : 'Copy and audit'} variant={secretCopied ? 'success' : 'accent'} size="xs" onClick={() => void copySecret()} />}
              {revealed && <span className="max-w-36 truncate rounded bg-slate-900 px-2 py-1 font-mono text-[10px] text-cyan-300" title={revealedSecret.secret}>{revealedSecret.secret}</span>}
            </>
          )}
        </div>
      );
    }
    if (fd.key === 'vrf_id') { const vrf = vrfById.get(String(row.vrf_id)); return <span>{vrf?.vrf_name || (row.vrf_id ? <span data-export-ignore>{row.vrf_id}</span> : '-')}</span>; }
    if (fd.key === 'site_id') { const s = siteById.get(String(row.site_id)); return s ? <span className="inline-flex items-center gap-1 rounded border border-cyan-100 bg-cyan-50 px-2 py-0.5 text-xs font-semibold text-cyan-700"><Building2 size={12} />{s.site_name}</span> : <span className="text-black/30">—</span>; }
    if (fd.key === 'status') { const val = row.status || 'active', opt = SITE_STATUS_OPTS.find(o => o.value === val); return <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-semibold ${STATUS_STYLE_MAP[val] || STATUS_STYLE_MAP.default}`}>{opt ? (zh ? opt.label : opt.labelEn) : val}</span>; }
    if (tab === 'interfaces' && ['interface_role', 'utilization_warn_pct', 'utilization_high_pct', 'utilization_critical_pct'].includes(fd.key)) {
      const p = interfaceMonitoringProfile(row);
      if (fd.key === 'interface_role') { const opt = INTERFACE_ROLE_OPTIONS.find(o => o.value === p.interface_role); return <span className="inline-flex items-center rounded-full border border-cyan-100 bg-cyan-50 px-2 py-0.5 text-[11px] font-semibold text-cyan-700">{zh ? opt?.label : opt?.labelEn}</span>; }
      return <span className="whitespace-nowrap text-[11px] tabular-nums text-slate-600">{p[fd.key as keyof InterfaceMonitoringProfile]}%</span>;
    }
    if (tab === 'sites' && ['country', 'state_province', 'city'].includes(fd.key)) { const f = formatSiteGeoCell(row, fd.key); return f ? <span>{f}</span> : <span className="text-black/30">—</span>; }
    if (tab === 'interfaces' && fd.key === 'oper_status') {
      const oper = String(row.oper_status || 'unknown'), admin = String(row.admin_status || 'unknown');
      const badge = (v: string) => (
        <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${v === 'up' ? STATUS_STYLE_MAP.active : v === 'down' ? STATUS_STYLE_MAP.offline : STATUS_STYLE_MAP.default}`}>
          {v === 'unknown' ? (zh ? '未采集' : 'N/A') : v}
        </span>
      );
      return <div className="inline-flex items-center gap-1">{badge(oper)}<span className="text-slate-300">/</span>{badge(admin)}</div>;
    }
    if (fd.key === 'oper_status' || fd.key === 'admin_status') { const v = row[fd.key] || 'unknown'; return <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-semibold ${v === 'up' ? STATUS_STYLE_MAP.active : v === 'down' ? STATUS_STYLE_MAP.offline : STATUS_STYLE_MAP.default}`}>{v === 'unknown' ? (zh ? '未采集' : 'Not collected') : v}</span>; }
    if (tab === 'credentials' && fd.key === 'credential_name') {
      const isSnmp = String(row.credential_type || '').toLowerCase().startsWith('snmp');
      return (
        <div className="flex min-w-0 items-center gap-2.5">
          <div className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border ${isSnmp ? 'border-violet-200/80 bg-violet-50 text-violet-600' : 'border-blue-200/80 bg-blue-50 text-blue-600'}`}>{isSnmp ? <Radio size={13} /> : <KeyRound size={13} />}</div>
          <span className="truncate text-sm font-semibold text-slate-800 dark:text-slate-100" title={String(row.credential_name || '')}>{row.credential_name || '—'}</span>
        </div>
      );
    }
    if (fd.key === 'credential_type') return row.credential_type ? <span className="inline-flex items-center rounded-md border border-slate-200/90 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600">{getCredTypeLabel(row.credential_type)}</span> : <span className="text-black/30">—</span>;
    if (tab === 'credentials' && fd.key === 'username') { const v = String(row.username || '').trim(); return v ? <span className="font-mono text-xs text-slate-700 dark:text-slate-200">{v}</span> : <span className="text-xs text-slate-400">—</span>; }
    if (fd.key === 'account_role') { const m = ACCOUNT_ROLE_META[row.account_role || 'login'] || ACCOUNT_ROLE_META.login; return <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${m.cls}`}>{zh ? m.zh : m.en}</span>; }
    const val = row[fd.key];
    if (val === '' || val == null) return <span className="text-black/30 dark:text-white/30">—</span>;
    const formatInterfaceIp = (r: any) => {
      const ip = String(r.interface_ip || '').trim();
      if (!ip) return '';
      if (ip.includes('/')) return ip;
      const plen = r.ip_prefix_length;
      return plen != null && String(plen).trim() !== '' ? `${ip}/${plen}` : ip;
    };
    const display = tab === 'devices' && fd.key === 'role'
      ? deviceRoleLabel(val, lang)
      : fd.key === 'mac_address'
        ? formatMacAddress(val)
        : (tab === 'interfaces' && fd.key === 'interface_ip' ? formatInterfaceIp(row) : String(val));
    return ['vlan_id', 'rd', 'username', 'ip_address', 'device_ip', 'interface_ip', 'mac_address', 'access_vlan'].includes(fd.key)
      ? <span className="rounded border border-black/[0.04] bg-black/[0.03] px-1.5 py-0.5 font-mono text-xs text-black/75">{display}</span>
      : <span className="text-sm font-medium text-black/75 dark:text-white/85">{display}</span>;
  };
  const tableColumns = FIELD_DEFS[tab].filter(f => !f.hideInTable);
  const hasTableActions = (!isReadOnlyTab && (canWrite || canDelete)) || (tab === 'devices' && canWrite) || (tab === 'interfaces' && canEditInterfaceProfile);
  const buildManagementExport = async () => {
    let exportRows = filteredRows;
    if (tab === 'interfaces') {
      const p = new URLSearchParams({ has_ip: 'true' }); if (appliedSearch.trim()) p.set('search', appliedSearch.trim());
      exportRows = await fetchAllPaginatedItems<any>('/api/cmdb/interfaces', p, 100);
    } else if (tab === 'sites' || tab === 'vrfs') {
      const query = appliedSearch.trim();
      const all = await fetchAllPaginatedItems<any>(endpointFor(tab), new URLSearchParams({ q: query }), 100);
      exportRows = tab === 'sites' ? dedupeSiteRows(all) : all;
      const q = query.toLowerCase();
      if (q) exportRows = exportRows.filter(r => FIELD_DEFS[tab].some(f => String(r[f.key] ?? '').toLowerCase().includes(q)));
    }
    return buildCmdbExportData(exportRows, tableColumns.map(field => ({
      key: field.key, header: zh ? field.label : field.labelEn, marker: field.secretFlag ? 'sensitive' as const : undefined,
      value: (row: any) => {
        if (field.secretFlag || ['password', 'old_password', 'old_enable_password', 'enable_password', 'snmp_community', 'snmpv3_auth_password', 'snmpv3_priv_password'].includes(field.key)) return '';
        if (field.key === 'site_id') return siteById.get(String(row.site_id))?.site_name || '';
        if (field.key === 'vrf_id') return vrfById.get(String(row.vrf_id))?.vrf_name || '';
        if (field.key === 'devices') return (Array.isArray(row.devices) ? row.devices : []).map((d: any) => d.hostname || d.ip_address).filter(Boolean).join(' · ') || '—';
        if (tab === 'interfaces' && field.key === 'device_hostname') return row.device_hostname || row.device_ip || '—';
        if (tab === 'interfaces' && field.key === 'interface_ip') {
          const ip = String(row.interface_ip || '').trim();
          if (!ip) return '—';
          if (ip.includes('/')) return ip;
          const plen = row.ip_prefix_length;
          return plen != null && String(plen).trim() !== '' ? `${ip}/${plen}` : ip;
        }
        if (tab === 'interfaces' && field.key === 'description') return interfaceDescription(row) || '—';
        if (tab === 'interfaces' && ['interface_role', 'utilization_warn_pct', 'utilization_high_pct', 'utilization_critical_pct'].includes(field.key)) {
          const p = interfaceMonitoringProfile(row);
          if (field.key === 'interface_role') { const o = INTERFACE_ROLE_OPTIONS.find(x => x.value === p.interface_role); return (zh ? o?.label : o?.labelEn) || p.interface_role; }
          return `${p[field.key as keyof InterfaceMonitoringProfile]}%`;
        }
        if (field.key === 'credential_type') return row.credential_type ? getCredTypeLabel(row.credential_type) : '—';
        if (field.key === 'account_role') return getAccountRoleLabel(row.account_role || 'login');
        if (tab === 'devices' && field.key === 'role') return deviceRoleLabel(row.role, lang);
        if (field.key === 'mac_address') return formatMacAddress(row.mac_address) || '—';
        if (field.key === 'status') { const o = SITE_STATUS_OPTS.find(x => x.value === (row.status || 'active')); return o ? (zh ? o.label : o.labelEn) : (row.status || 'active'); }
        if (tab === 'sites' && ['country', 'state_province', 'city'].includes(field.key)) return formatSiteGeoCell(row, field.key) || '—';
        const v = row[field.key]; return v === '' || v == null ? '—' : v;
      },
    })));
  };
  const vlanColumns = useMemo<VirtualColumnDef<any>[]>(() => [
    { key: 'vlan_id', header: 'VLAN ID', className: 'whitespace-nowrap font-mono text-xs font-bold text-cyan-800 dark:text-cyan-300', renderCell: r => String(r.vlan_id ?? '—') },
    { key: 'name', header: zh ? '名称' : 'Name', className: 'max-w-[200px] text-sm font-semibold text-slate-800 dark:text-slate-200', renderCell: r => <span className="block truncate" title={String(r.name || '—')}>{String(r.name || '—')}</span> },
    { key: 'device_site', header: zh ? '站点 / 设备' : 'Site / Device', className: 'max-w-[240px] text-xs text-slate-700 dark:text-slate-300', renderCell: r => { const top = String(r.site_name || r.device_hostname || ''), sub = r.site_name && r.device_hostname ? String(r.device_hostname) : String(r.device_ip || ''); return (<><span className="block truncate font-medium" title={top || sub}>{top || sub || '—'}</span>{top && sub && <span className="mt-0.5 block truncate text-[11px] text-slate-400" title={sub}>{sub}</span>}</>); } },
    { key: 'prefixes_gw', header: zh ? '网段 / 网关' : 'Prefixes / Gateway', className: 'max-w-[260px] text-xs text-slate-700 dark:text-slate-300', renderCell: r => { const p = splitVlanValues(r.prefixes).join(' · '), g = String(r.gateway || ''); return (<><span className="block truncate" title={p || '—'}>{p || '—'}</span>{g && <span className="mt-0.5 block truncate font-mono text-[11px] text-slate-500">{g}</span>}</>); } },
    { key: 'vrf_name', header: 'VRF', className: 'max-w-[140px] text-xs text-slate-700', renderCell: r => <span className="block truncate">{String(r.vrf_name || '—')}</span> },
    { key: 'status', header: zh ? '状态' : 'Status', className: 'whitespace-nowrap text-xs', renderCell: r => { const s = String(r.status || '').trim(), lbl = zh ? ({ active: '启用', reserved: '预留', deprecated: '已弃用' }[s] || s) : ({ active: 'Active', reserved: 'Reserved', deprecated: 'Deprecated' }[s] || s); return lbl ? <span className="inline-flex rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 font-semibold text-slate-600">{lbl}</span> : <span className="text-slate-400">—</span>; } },
    {
      key: '_actions', header: zh ? '操作' : 'Actions', align: 'right', isAction: true, width: 132,
      headerClassName: 'sticky right-0 z-[2] bg-slate-50 dark:bg-slate-800 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
      className: 'sticky right-0 z-[1] bg-white dark:bg-slate-900 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
      renderCell: r => (
        <div className="inline-flex items-center justify-end gap-1">
          <ActionIconButton icon={Eye} label={zh ? '查看明细' : 'View details'} variant="accent" onClick={() => void loadVlanDetails(r)} />
          {!isReadOnlyTab && !r.cmdb_observed_only && (
            <>
              {canWrite && <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openEdit(r)} size="sm" />}
              {canDelete && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setConfirmDelete(r); setSiteReplacementId(''); setDeleteError(''); }} size="sm" />}
            </>
          )}
        </div>
      ),
    },
  ], [canDelete, canWrite, isReadOnlyTab, loadVlanDetails, zh]); // eslint-disable-line react-hooks/exhaustive-deps
  const genericColumns = useMemo<VirtualColumnDef<any>[]>(() => {
    const cols: VirtualColumnDef<any>[] = tableColumns.map((c, idx) => ({
      key: c.key, className: tab === 'interfaces' ? 'whitespace-nowrap' : undefined, renderCell: r => renderCell(r, c),
      header: idx === tableColumns.length - 1 && !hasTableActions ? (<div className="flex w-full items-center justify-between gap-2"><span>{zh ? c.label : c.labelEn}</span><TableExportMenu tableRef={exportTableRef} filename={`cmdb-${tab}`} language={lang} disabled={loading} exportData={buildManagementExport} /></div>) : (zh ? c.label : c.labelEn),
    }));
    if (hasTableActions) {
      cols.push({
        key: '_actions', isAction: true, align: 'right', width: tab === 'credentials' ? 92 : 120,
        headerClassName: 'sticky right-0 z-[2] bg-slate-50 dark:bg-slate-800 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
        className: 'sticky right-0 z-[1] bg-white dark:bg-slate-900 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
        header: (<div className="flex items-center justify-end gap-2"><span>{tab === 'interfaces' ? (zh ? '配置' : 'Configure') : (zh ? '操作' : 'Actions')}</span>{tab !== 'credentials' && <TableExportMenu tableRef={exportTableRef} filename={`cmdb-${tab}`} language={lang} disabled={loading} exportData={buildManagementExport} />}</div>),
        renderCell: r => {
          const iid = String(r.id || '').trim(), canEditProf = canEditInterfaceProfile && Boolean(iid) && r.profile_editable !== false && !iid.startsWith('ipinv-') && !iid.startsWith('cmdb-interface-observed:');
          return (
            <ActionIconGroup label={zh ? '记录操作' : 'Record actions'}>
              {tab === 'devices' ? (
                <ActionIconButton
                  icon={RefreshCw}
                  label={zh ? '采集该设备接口' : 'Collect device interfaces'}
                  variant="accent"
                  disabled={interfaceSyncing}
                  onClick={() => void triggerInterfaceSync([String(r.id || '')], String(r.hostname || r.ip_address || r.id || ''))}
                />
              ) : tab === 'interfaces' ? (canEditProf ? <ActionIconButton icon={Pencil} label={zh ? '编辑监控配置' : 'Edit monitoring profile'} variant="accent" onClick={() => openInterfaceProfile(r)} /> : null)
                : (
                  <>
                    {canWrite && <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} onClick={() => openEdit(r)} />}
                    {canDelete && <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { setConfirmDelete(r); setSiteReplacementId(''); setDeleteError(''); }} />}
                  </>
                )}
            </ActionIconGroup>
          );
        },
      });
    }
    return cols;
  }, [canDelete, canEditInterfaceProfile, canWrite, hasTableActions, lang, loading, tab, tableColumns, zh, siteById, vrfById, revealedSecret, secretLoadingKey, secretCopied, openDevicePopover, credentialDeviceDetails, credentialDeviceLoading, geoLookupMaps]); // eslint-disable-line react-hooks/exhaustive-deps
  const vlanDetailColumns = useMemo<VirtualColumnDef<any>[]>(() => [
    { key: 'source', header: zh ? '来源' : 'Source', renderCell: i => <span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-semibold text-slate-600">{String(i.source || '—').toUpperCase()}</span> },
    { key: 'device_hostname', header: zh ? '设备名称' : 'Device', renderCell: i => <span className="font-semibold text-slate-700">{i.device_hostname || '—'}</span> },
    { key: 'device_ip', header: zh ? '设备 IP' : 'Device IP', className: 'font-mono', renderCell: i => i.device_ip || '—' },
    { key: 'interface_name', header: zh ? '接口' : 'Interface', className: 'font-mono', renderCell: i => i.interface_name || '—' },
    { key: 'description', header: zh ? '接口描述' : 'Interface description', renderCell: i => i.description || '—' },
    { key: 'ip_address', header: zh ? 'IP 地址' : 'IP address', className: 'font-mono', renderCell: i => i.ip_address || '—' },
    { key: 'mac_address', header: zh ? 'MAC 地址' : 'MAC address', className: 'font-mono', renderCell: i => formatMacAddress(i.mac_address) || '—' },
    { key: 'last_updated', header: zh ? '来源时间' : 'Collected at', className: 'whitespace-nowrap text-slate-500', renderCell: i => formatDateCell(i.last_updated, zh) || '—' },
  ], [zh]);
  const interfaceProfileFields = useMemo<FieldSpec<InterfaceMonitoringProfileForm>[]>(() => [
    { name: 'interface_role', label: { zh: '接口角色', en: 'Interface role' }, type: 'select', colSpan: 2, options: INTERFACE_ROLE_OPTIONS.map(o => ({ value: o.value, label: zh ? o.label : o.labelEn })) },
    { name: 'utilization_warn_pct', label: { zh: '预警阈值 (%)', en: 'Warning (%)' }, type: 'number', min: 0, max: 100, step: 0.1 },
    { name: 'utilization_high_pct', label: { zh: '高位阈值 (%)', en: 'High (%)' }, type: 'number', min: 0, max: 100, step: 0.1 },
    { name: 'utilization_critical_pct', label: { zh: '严重阈值 (%)', en: 'Critical (%)' }, type: 'number', min: 0, max: 100, step: 0.1 },
  ], [zh]);
  const applySearch = () => {
    const q = (tab === 'vlans' ? vlanSearchInput : search).trim();
    if (tab === 'vlans') { setVlanSearchInput(q); setVlanSearchQuery(q); } else { setSearch(q); setServerSearchQuery(q); }
    setPage(1);
  };
  const applyInterfaceSearch = () => { const q = interfaceSearchInput.trim(); setInterfaceSearchInput(q); setInterfaceSearchQuery(q); setInterfacePage(1); };
  const vlanFilteredRows = tab === 'vlans' ? rows : [];
  const pageTitle = tab === 'credentials' ? (zh ? '凭据中心' : 'Credentials')
    : tab === 'sites' ? (zh ? '站点管理' : 'Sites')
    : (tab === 'vlans' || tab === 'vlan-business') ? (zh ? 'VLAN 与业务' : 'VLANs & Business')
    : (tab === 'interfaces' || tab === 'vrfs') ? (zh ? '接口与 VRF' : 'Interfaces & VRF')
    : (zh ? '资产与设备' : 'Assets & Devices');
  const pageIcon = tab === 'credentials' ? KeyRound : tab === 'sites' ? Building2 : (tab === 'vlans' || tab === 'vlan-business') ? Layers : (tab === 'interfaces' || tab === 'vrfs') ? Network : Server;
  const vlanDetailRows = useMemo(() => {
    if (!vlanDetailRow) return [];
    const ports = Array.isArray(vlanDetailRow.port_detail_rows) ? vlanDetailRow.port_detail_rows.map((i: any) => ({
      source: '接口', ip_address: '', mac_address: '', device_hostname: i.device_hostname || '', device_ip: i.device_ip || '',
      interface_name: i.interface_name || '', description: i.description || '', last_updated: vlanDetailRow.last_discovered_at || '',
    })) : [];
    return [...ports, ...(Array.isArray(vlanDetailRow.endpoint_details) ? vlanDetailRow.endpoint_details : [])];
  }, [vlanDetailRow]);
  return (
    <div className="flex h-full min-h-0 min-w-0 w-full flex-col overflow-hidden">
      <PageHero
        icon={pageIcon}
        eyebrow="CMDB"
        title={pageTitle}
        actions={tab === 'credentials' ? (
          <div className="flex flex-wrap items-center justify-end gap-2">
            <input ref={credentialImportInputRef} type="file" accept=".xlsx,.xls,.csv" className="hidden" onChange={e => void handleCredentialImportFile(e.target.files?.[0])} />
            <div className="inline-flex items-center gap-1.5" role="group" aria-label={zh ? '凭据导入导出' : 'Credential import and export'}>
              {canWrite && (
                <>
                  <button type="button" disabled={credTransferBusy.template} onClick={downloadCredentialImportTemplate} title={zh ? '下载凭据导入模板' : 'Download credential import template'} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-medium text-slate-600 hover:border-blue-300 hover:bg-blue-50/60 hover:text-blue-700 disabled:opacity-50"><FileSpreadsheet size={13} className="text-slate-400" />{zh ? '模板' : 'Template'}</button>
                  <button ref={credentialImportTriggerRef} type="button" onClick={() => credentialImportInputRef.current?.click()} title={zh ? '批量上传凭据' : 'Upload credentials'} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-medium text-slate-600 hover:border-blue-300 hover:bg-blue-50/60 hover:text-blue-700"><Upload size={13} className="text-slate-400" />{zh ? '导入' : 'Import'}</button>
                </>
              )}
              <button type="button" disabled={credTransferBusy.exporting} onClick={exportCredentialInventory} title={zh ? '导出凭据清单（密码为空）' : 'Export credentials (passwords blank)'} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-medium text-slate-600 hover:border-blue-300 hover:bg-blue-50/60 hover:text-blue-700 disabled:opacity-50"><Download size={13} className="text-slate-400" />{zh ? '导出' : 'Export'}</button>
            </div>
            {!isReadOnlyTab && canWrite && <button onClick={openCreate} className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-gradient-to-r from-cyan-500 to-blue-600 px-4 text-xs font-bold text-white shadow-sm hover:from-cyan-600 hover:to-blue-700"><Plus size={14} />{zh ? '新建凭据' : 'New Credential'}</button>}
          </div>
        ) : undefined}
        extras={tab === 'credentials' ? undefined : (
          <div className="flex w-full flex-wrap items-center justify-between gap-2.5 sm:gap-3">
            <div className="flex max-w-full flex-wrap items-center gap-2">
              {(tab === 'vlans' || tab === 'vlan-business') && (
                <div className="inline-flex max-w-full overflow-x-auto rounded-lg border border-slate-200 bg-slate-50 p-0.5" role="tablist" aria-label={zh ? 'VLAN 视图' : 'VLAN views'}>
                  {([['vlans', zh ? 'VLAN 台账' : 'VLANs'], ['vlan-business', zh ? '业务归属绑定' : 'Business Bindings']] as const).map(([key, label]) => (
                    <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => switchSubTab(key)} className={`whitespace-nowrap rounded-md px-3 py-1.5 text-xs font-semibold transition ${tab === key ? 'bg-white text-cyan-700 shadow-sm' : 'text-slate-500 hover:text-slate-800'}`}>{label}</button>
                  ))}
                </div>
              )}
              {(tab === 'interfaces' || tab === 'vrfs') && (
                <div className="inline-flex max-w-full overflow-x-auto rounded-lg border border-slate-200 bg-slate-50 p-0.5" role="tablist" aria-label={zh ? '接口与 VRF 视图' : 'Interface and VRF views'}>
                  {([['interfaces', zh ? '接口台账' : 'Interfaces'], ['vrfs', zh ? 'VRF 管理' : 'VRFs']] as const).map(([key, label]) => (
                    <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => switchSubTab(key)} className={`whitespace-nowrap rounded-md px-3 py-1.5 text-xs font-semibold transition ${tab === key ? 'bg-white text-cyan-700 shadow-sm' : 'text-slate-500 hover:text-slate-800'}`}>{label}</button>
                  ))}
                </div>
              )}
              {!isReadOnlyTab && canWrite && <button onClick={openCreate} className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-md bg-blue-600 px-4 text-sm font-medium text-white hover:bg-blue-700 sm:h-9"><Plus size={14} />{zh ? '新建' : 'New'}</button>}
            </div>
            <div className="flex w-full flex-wrap items-center justify-start gap-2 sm:ml-auto sm:w-auto sm:justify-end">
              {tab === 'interfaces' && canWrite && <button onClick={() => void triggerInterfaceSync()} disabled={interfaceSyncing} className="inline-flex h-10 items-center gap-1.5 rounded-md border border-blue-200 bg-white px-3 text-sm font-medium text-blue-700 hover:bg-blue-50 disabled:opacity-50 sm:h-9"><RefreshCw size={14} className={interfaceSyncing ? 'animate-spin' : ''} />{zh ? '立即采集接口' : 'Collect Interfaces'}</button>}
              {tab === 'vrfs' && !isReadOnlyTab && canWrite && <button onClick={() => void triggerVrfSync()} disabled={vrfSyncing} className="inline-flex h-10 items-center gap-1.5 rounded-md border border-blue-200 bg-white px-3 text-sm font-medium text-blue-700 hover:bg-blue-50 disabled:opacity-50 sm:h-9"><RefreshCw size={14} className={vrfSyncing ? 'animate-spin' : ''} />{zh ? '自动采集 VRF' : 'Auto-Discover VRFs'}</button>}
              {tab === 'sites' && canWrite && (
                <>
                  <input ref={siteImportInputRef} type="file" accept=".xlsx,.xls,.csv" className="hidden" onChange={e => void handleSiteImportFile(e.target.files?.[0])} />
                  <ActionIconGroup label={zh ? '站点导入导出' : 'Site import and export'}>
                    <ActionIconButton icon={FileSpreadsheet} label={zh ? '下载导入模板' : 'Download template'} variant="accent" onClick={downloadSiteImportTemplate} />
                    <ActionIconButton ref={siteImportTriggerRef} icon={Upload} label={zh ? '导入站点' : 'Import sites'} variant="accent" onClick={() => siteImportInputRef.current?.click()} />
                  </ActionIconGroup>
                </>
              )}
              {tab !== 'interfaces' && (
                <>
                  {tab === 'vlans' && (
                    <select value={vlanStatusFilter} onChange={e => { setVlanStatusFilter(e.target.value); setPage(1); }} className="h-10 min-w-0 flex-1 rounded-md border border-slate-200 bg-white px-3 text-sm text-slate-600 sm:h-9 sm:flex-none">
                      <option value="all">{zh ? '所有状态' : 'All Status'}</option><option value="active">{zh ? '使用中' : 'Active'}</option>
                      <option value="reserved">{zh ? '已保留' : 'Reserved'}</option><option value="deprecated">{zh ? '已弃用' : 'Deprecated'}</option>
                    </select>
                  )}
                  {tab === 'vlan-business' && (
                    <select value={vlanBusinessStatusFilter} onChange={e => { setVlanBusinessStatusFilter(e.target.value); setPage(1); }} aria-label={zh ? '业务绑定状态' : 'Binding status'} className="h-10 min-w-0 flex-1 rounded-md border border-slate-200 bg-white px-3 text-sm text-slate-600 sm:h-9 sm:flex-none">
                      <option value="">{zh ? '所有状态' : 'All Status'}</option><option value="active">{zh ? '启用' : 'Active'}</option>
                      <option value="planned">{zh ? '规划中' : 'Planned'}</option><option value="retired">{zh ? '已停用' : 'Retired'}</option>
                    </select>
                  )}
                  <div className="flex w-full min-w-0 items-center gap-2 sm:w-auto">
                    <div className="relative min-w-0 flex-1 sm:flex-none">
                      <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                      <input type="text" value={tab === 'vlans' ? vlanSearchInput : search} onChange={e => (tab === 'vlans' ? setVlanSearchInput(e.target.value) : setSearch(e.target.value))} onKeyDown={e => { if (e.key === 'Enter' && serverPaginatedTab) applySearch(); }} placeholder={tab === 'vlans' ? (zh ? '搜索 VLAN ID 或名称...' : 'Search VLAN ID or name...') : tab === 'vlan-business' ? (zh ? '搜索业务、部门、负责人或 VLAN ID...' : 'Search business, department, owner or VLAN ID...') : (zh ? '搜索当前列表...' : 'Search current list...')} aria-label={tab === 'vlans' ? (zh ? '搜索 VLAN ID 或名称' : 'Search VLAN ID or name') : tab === 'vlan-business' ? (zh ? '搜索业务绑定' : 'Search VLAN business bindings') : (zh ? '搜索当前列表' : 'Search current list')} className="h-10 w-full min-w-0 rounded-md border border-slate-200 bg-white py-2 pl-10 pr-9 text-sm outline-none focus:border-blue-500 sm:h-9 sm:w-64" />
                      {(tab === 'vlans' ? vlanSearchInput : search) && <button type="button" onClick={() => { if (tab === 'vlans') { setVlanSearchInput(''); setVlanSearchQuery(''); } else { setSearch(''); if (serverPaginatedTab) setServerSearchQuery(''); } setPage(1); }} aria-label={zh ? '清除搜索' : 'Clear search'} className="search-clear-button absolute right-3 top-1/2 -translate-y-1/2"><X size={14} /></button>}
                    </div>
                    {serverPaginatedTab && <button type="button" onClick={applySearch} className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-md border border-blue-200 bg-white px-3 text-sm font-medium text-blue-700 hover:bg-blue-50 sm:h-9"><Search size={14} />{zh ? '搜索' : 'Search'}</button>}
                  </div>
                </>
              )}
            </div>
          </div>
        )}
      />
      <div className="min-h-0 min-w-0 flex-1 overflow-auto px-3 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:px-6 sm:py-5" style={{ background: 'rgba(248, 250, 252, 0.5)' }}>
        {error && <div role="alert" className="mb-4 flex items-center gap-2 rounded-2xl border border-rose-200/60 bg-rose-50/70 px-4 py-3 text-sm text-rose-600"><ShieldAlert size={16} /><span className="flex-1">{error}</span><button type="button" onClick={() => setError('')} aria-label={zh ? '关闭错误' : 'Dismiss error'}><X size={15} /></button></div>}
        {notice && <div className="mb-4 flex items-center gap-2 rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700"><Check size={16} /><span className="flex-1">{notice}</span><button type="button" onClick={() => setNotice('')} aria-label={zh ? '关闭提示' : 'Dismiss notification'}><X size={16} /></button></div>}
        {(tab === 'interfaces' || tab === 'devices') && (interfaceJobStatus?.job_id || interfaceJobSummary?.job_id || interfaceSyncing) && (
          <div>
            {!interfaceSyncing && !interfaceJobStatus?.job_id && interfaceJobSummary?.job_id && (
              <div className="mb-1 flex justify-end"><button type="button" onClick={() => setInterfaceJobSummary(null)} className="flex items-center gap-1 text-xs text-slate-500 hover:text-slate-700"><X size={14} />{zh ? '关闭采集结果' : 'Dismiss collection result'}</button></div>
            )}
            <CmdbInterfaceCollectionProgress job={interfaceJobStatus || interfaceJobSummary} language={language} loading={interfaceSyncing && !interfaceJobStatus?.job_id} />
          </div>
        )}
        {tab === 'credentials' && credentialJobStatus?.job_id && (() => {
          const targets = Array.isArray(credentialJobStatus.targets) ? credentialJobStatus.targets : [];
          const failed = targets.filter((t: any) => ['failed', 'timeout'].includes(String(t.status || '').toLowerCase()));
          const done = Number(credentialJobStatus.success_count || 0) + Number(credentialJobStatus.failed_count || 0) + Number(credentialJobStatus.cancelled_count || 0);
          const total = Number(credentialJobStatus.total_targets || targets.length || 0);
          const pct = Math.max(0, Math.min(100, Number(credentialJobStatus.progress || (total ? (done / total) * 100 : 0))));
          return (
            <div className={`mb-4 rounded-2xl border px-4 py-3 ${failed.length ? 'border-rose-200 bg-rose-50/70' : 'border-cyan-200 bg-cyan-50/70'}`}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2"><KeyRound size={16} className={failed.length ? 'text-rose-600' : 'text-cyan-600'} /><div className="text-sm font-semibold text-[#164e63]">{zh ? '密码同步进度' : 'Password sync progress'} · <span className="font-mono text-xs">{credentialJobStatus.job_id}</span></div></div>
                <div className="flex items-center gap-2">
                  <span className="text-xs font-semibold text-slate-600">{credentialJobStatus.success_count || 0} / {total}</span>
                  <button type="button" onClick={() => navigate('/automation/history')} className="rounded-lg border border-cyan-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-cyan-700">{zh ? '执行历史' : 'Execution history'}</button>
                  <button type="button" onClick={() => setCredentialJobDetailsOpen(p => !p)} className="rounded-lg border border-black/10 bg-white p-1.5 text-black/45">{credentialJobDetailsOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}</button>
                </div>
              </div>
              <div className="mt-2 h-2 overflow-hidden rounded-full bg-white/80"><div className={`h-full rounded-full ${failed.length ? 'bg-rose-500' : 'bg-cyan-500'}`} style={{ width: `${pct}%` }} /></div>
              {credentialJobDetailsOpen && failed.length > 0 && <div className="mt-2 rounded-xl border border-rose-200 bg-white/80 p-2 text-[11px] text-rose-700">{failed.map((t: any) => <div key={t.id || t.target_id}>{t.target_hostname || t.target_id}: {t.error_message || 'Failed'}</div>)}</div>}
            </div>
          );
        })()}
        {tab === 'interfaces' && (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border border-black/5 bg-white px-3.5 py-2.5 shadow-sm dark:bg-slate-900 sm:gap-3 sm:px-4">
            <span className="text-xs font-medium text-slate-500" aria-live="polite">{zh ? `共 ${interfaceStats.total} 个接口` : `${interfaceStats.total} interfaces`}</span>
            <div className="flex w-full min-w-0 items-center gap-2 sm:w-auto">
              <div className="relative min-w-0 flex-1 sm:flex-none">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                <input id="cmdb-interface-search" type="text" value={interfaceSearchInput} placeholder={zh ? '搜索设备、接口或 IP' : 'Search device, interface or IP'} aria-label={zh ? '搜索接口' : 'Search interfaces'} onChange={e => setInterfaceSearchInput(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); applyInterfaceSearch(); } }} className="h-10 w-full rounded-xl border border-slate-200 bg-slate-50 py-1.5 pl-9 pr-8 text-xs text-slate-700 outline-none focus:border-cyan-400 sm:h-auto sm:w-56" />
                {interfaceSearchInput && <button type="button" onClick={() => { setInterfaceSearchInput(''); setInterfaceSearchQuery(''); setInterfacePage(1); }} aria-label={zh ? '清除接口搜索' : 'Clear interface search'} className="search-clear-button absolute right-2 top-1/2 -translate-y-1/2"><X size={13} /></button>}
              </div>
              {isMobile && <TableExportMenu filename={`cmdb-${tab}`} language={lang} disabled={loading} exportData={buildManagementExport} />}
            </div>
          </div>
        )}
        {tab === 'vlans' ? (
          <section className="min-w-0 rounded-2xl border border-slate-200/80 bg-white/95 shadow-sm dark:border-slate-800 dark:bg-slate-900/95">
            <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-black/5 px-3.5 py-3 sm:gap-3 sm:px-4">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <select value={vlanSiteFilter} onChange={e => { setVlanSiteFilter(e.target.value); setPage(1); }} aria-label={zh ? '按站点筛选' : 'Filter by site'} className="h-10 min-w-0 rounded-md border border-slate-200 bg-white px-3 text-sm text-slate-600 sm:h-9">
                  <option value="">{zh ? '全部站点' : 'All sites'}</option>
                  {sites.map(s => <option key={s.id} value={s.id}>{s.site_name || s.site_code || s.id}</option>)}
                </select>
                {vlanSiteFilter && <button type="button" onClick={() => { setVlanSiteFilter(''); setPage(1); }} className="inline-flex h-10 items-center gap-1 rounded-md border border-cyan-200 bg-cyan-50 px-2.5 text-xs font-semibold text-cyan-700 sm:h-9"><X size={12} />{zh ? '清除筛选' : 'Clear filter'}</button>}
              </div>
              <div className="flex items-center gap-2">
                <span className="text-xs text-slate-400">{vlanListMeta.total} {zh ? '条' : 'records'}</span>
                <ActionIconButton icon={RefreshCw} label={zh ? '刷新 VLAN 列表' : 'Refresh VLAN list'} variant="accent" disabled={loading} iconClassName={loading ? 'animate-spin' : undefined} onClick={() => void load()} />
                <TableExportMenu tableRef={exportTableRef} filename="cmdb-vlan-inventory" language={lang} disabled={loading} exportData={async () => buildCmdbVlanExportData(await fetchAllPaginatedItems<any>('/api/cmdb/vlans', buildVlanQueryParams(vlanSearchQuery.trim(), { include_details: 'true' }), 100), zh)} />
              </div>
            </div>
            {isMobile ? (
              <>
                <div className="p-3">
                  {loading ? (
                    <div className="py-12 text-center text-xs text-slate-400">{zh ? '正在加载 VLAN 资产数据...' : 'Loading VLAN data...'}</div>
                  ) : vlanFilteredRows.length === 0 ? (
                    <div className="py-12 text-center text-xs text-slate-400">{zh ? '没有匹配的 VLAN 记录' : 'No matching VLAN records found'}</div>
                  ) : (
                    <MobileCardList>
                      {vlanFilteredRows.map((r, i) => {
                        const s = String(r.status || '').trim();
                        const statusLabel = zh ? ({ active: '启用', reserved: '预留', deprecated: '已弃用' }[s] || s) : ({ active: 'Active', reserved: 'Reserved', deprecated: 'Deprecated' }[s] || s);
                        const siteDev = [r.site_name, r.device_hostname || r.device_ip].filter(Boolean).join(' · ');
                        const prefixes = splitVlanValues(r.prefixes).join(' · ');
                        return (
                          <MobileCard
                            key={`${r.device_id || r.device_hostname || r.site_id || 'd'}-${r.vlan_id}-${r.id || i}`}
                            title={<span className="break-words"><span className="mr-1.5 font-mono text-cyan-700">VLAN {String(r.vlan_id ?? '—')}</span>{String(r.name || '')}</span>}
                            subtitle={siteDev || '—'}
                            badge={statusLabel ? <span className="inline-flex rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-semibold text-slate-600">{statusLabel}</span> : undefined}
                            actions={(
                              <>
                                <button type="button" onClick={() => void loadVlanDetails(r)} className="inline-flex min-h-[38px] items-center gap-1 rounded-lg border border-cyan-200 bg-cyan-50 px-3 text-xs font-semibold text-cyan-700"><Eye size={13} />{zh ? '查看明细' : 'View details'}</button>
                                {!isReadOnlyTab && !r.cmdb_observed_only && canWrite && <button type="button" onClick={() => openEdit(r)} className="inline-flex min-h-[38px] items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700"><Pencil size={13} />{zh ? '编辑' : 'Edit'}</button>}
                                {!isReadOnlyTab && !r.cmdb_observed_only && canDelete && <button type="button" onClick={() => { setConfirmDelete(r); setSiteReplacementId(''); setDeleteError(''); }} className="inline-flex min-h-[38px] items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 text-xs font-semibold text-rose-700"><Trash2 size={13} />{zh ? '删除' : 'Delete'}</button>}
                              </>
                            )}
                          >
                            <MobileCardField label={zh ? '网段' : 'Prefixes'} value={prefixes || '—'} />
                            {r.gateway && <MobileCardField label={zh ? '网关' : 'Gateway'} value={<span className="font-mono">{String(r.gateway)}</span>} />}
                            <MobileCardField label="VRF" value={String(r.vrf_name || '—')} />
                          </MobileCard>
                        );
                      })}
                    </MobileCardList>
                  )}
                </div>
                <Pagination currentPage={page} totalItems={vlanListMeta.total} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={s => { setPageSize(s); setPage(1); }} language={lang} alwaysVisible compactWhenSinglePage />
              </>
            ) : (
              <VirtualDataTable rows={vlanFilteredRows} columns={vlanColumns} getRowKey={(r, i) => `${r.device_id || r.device_hostname || r.site_id || 'd'}-${r.vlan_id}-${r.id || i}`} language={lang} loading={false} emptyTitle={loading ? (zh ? '正在加载 VLAN 资产数据...' : 'Loading VLAN data...') : (zh ? '没有匹配的 VLAN 记录' : 'No matching VLAN records found')} pagination={{ currentPage: page, totalItems: vlanListMeta.total, itemsPerPage: pageSize, onPageChange: setPage, onItemsPerPageChange: s => { setPageSize(s); setPage(1); }, alwaysVisible: true, compactWhenSinglePage: true }} />
            )}
          </section>
        ) : (
          <div className="w-full space-y-4">
            {tab === 'credentials' && (
              <>
                <div className="grid grid-cols-2 gap-2.5 sm:gap-3 lg:grid-cols-4">
                  {([['all', zh ? '全部凭据' : 'All Credentials', credentialStats.total, ShieldCheck], ['ssh', zh ? 'SSH 登录凭据' : 'SSH Login', credentialStats.ssh, KeyRound], ['snmp', zh ? 'SNMP 采集凭据' : 'SNMP Collection', credentialStats.snmp, Radio], ['unbound', zh ? '未绑定闲置' : 'Unbound / Idle', credentialStats.unbound, Server]] as const).map(([key, label, value, Icon]) => (
                    <button key={key} type="button" onClick={() => { setCredentialFilter(p => (p === key && key !== 'all' ? 'all' : key)); setPage(1); }} className={`flex min-w-0 items-center justify-between gap-2 rounded-2xl border p-3 text-left transition-all sm:p-3.5 ${credentialFilter === key ? 'border-blue-500/70 bg-blue-50/60 ring-2 ring-blue-500/15' : 'border-slate-200/80 bg-white hover:border-slate-300'}`}>
                      <div className="min-w-0"><div className="truncate text-xs font-medium text-slate-500">{label}</div><div className="mt-1 text-2xl font-bold tabular-nums text-slate-900">{value}</div></div>
                      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-blue-600"><Icon size={16} /></div>
                    </button>
                  ))}
                </div>
                <div className="flex items-center justify-between gap-2">
                  <div className="relative w-full max-w-full sm:w-72">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                    <input type="text" value={search} onChange={e => { setSearch(e.target.value); setPage(1); }} placeholder={zh ? '搜索凭据名称、用户名或角色…' : 'Search credential name, username or role…'} aria-label={zh ? '搜索凭据名称、用户名或角色' : 'Search credential name, username or role'} className="h-10 w-full rounded-lg border border-slate-200 bg-white pl-9 pr-8 text-xs text-slate-700 outline-none focus:border-blue-500 sm:h-9" />
                    {search && <button type="button" onClick={() => { setSearch(''); setPage(1); }} aria-label={zh ? '清除搜索' : 'Clear search'} className="search-clear-button absolute right-2.5 top-1/2 -translate-y-1/2"><X size={13} /></button>}
                  </div>
                </div>
              </>
            )}
            {isMobile ? (
              <div className="overflow-hidden rounded-2xl border border-slate-200/80 bg-white/95 shadow-sm dark:border-slate-800 dark:bg-slate-900/95">
                {tab !== 'credentials' && tab !== 'interfaces' && (
                  <div className="flex items-center justify-between border-b border-slate-100 px-3.5 py-2 text-xs text-slate-500">
                    <span>{zh ? `共 ${totalForTab} 条` : `${totalForTab} items`}</span>
                    <TableExportMenu filename={`cmdb-${tab}`} language={lang} disabled={loading} exportData={buildManagementExport} />
                  </div>
                )}
                <div className="p-3">
                  {loading ? (
                    <div className="py-12 text-center text-xs text-slate-400">{zh ? '加载中…' : 'Loading…'}</div>
                  ) : visibleRows.length === 0 ? (
                    <div className="py-12 text-center text-xs text-slate-400">{zh ? '无匹配的数据记录' : 'No matching records found'}</div>
                  ) : (
                    <MobileCardList>
                      {visibleRows.map((row, idx) => {
                        const titleCol = tableColumns[0];
                        const badgeCol = tableColumns.find(c => ['account_role', 'status', 'oper_status'].includes(c.key));
                        const detailCols = tableColumns.filter(c => c.key !== titleCol?.key && c.key !== badgeCol?.key);
                        const iid = String(row.id || '').trim();
                        const canEditProf = canEditInterfaceProfile && Boolean(iid) && row.profile_editable !== false && !iid.startsWith('ipinv-') && !iid.startsWith('cmdb-interface-observed:');
                        const cardActions = hasTableActions ? (
                          tab === 'devices' ? (
                            <button type="button" disabled={interfaceSyncing} onClick={() => void triggerInterfaceSync([String(row.id || '')], String(row.hostname || row.ip_address || row.id || ''))} className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-cyan-200 bg-cyan-50 px-3 text-xs font-semibold text-cyan-700 disabled:opacity-50"><RefreshCw size={13} className={interfaceSyncing ? 'animate-spin' : ''} />{zh ? '采集接口' : 'Collect interfaces'}</button>
                          ) : tab === 'interfaces' ? (canEditProf ? (
                            <button type="button" onClick={() => openInterfaceProfile(row)} className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-cyan-200 bg-cyan-50 px-3 text-xs font-semibold text-cyan-700"><Pencil size={13} />{zh ? '编辑监控配置' : 'Edit profile'}</button>
                          ) : undefined) : (
                            <>
                              {canWrite && <button type="button" onClick={() => openEdit(row)} className="inline-flex min-h-[38px] items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700"><Pencil size={13} />{zh ? '编辑' : 'Edit'}</button>}
                              {canDelete && <button type="button" onClick={() => { setConfirmDelete(row); setSiteReplacementId(''); setDeleteError(''); }} className="inline-flex min-h-[38px] items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 text-xs font-semibold text-rose-700"><Trash2 size={13} />{zh ? '删除' : 'Delete'}</button>}
                            </>
                          )
                        ) : undefined;
                        return (
                          <MobileCard
                            key={row.id ?? idx}
                            title={titleCol ? renderCell(row, titleCol) : '—'}
                            badge={badgeCol ? renderCell(row, badgeCol) : undefined}
                            actions={cardActions}
                          >
                            {detailCols.map((col) => (
                              <MobileCardField key={col.key} label={zh ? col.label : col.labelEn} value={renderCell(row, col)} />
                            ))}
                          </MobileCard>
                        );
                      })}
                    </MobileCardList>
                  )}
                </div>
                <Pagination
                  currentPage={tab === 'interfaces' ? interfacePage : page}
                  totalItems={tab === 'interfaces' ? interfaceListMeta.total : totalForTab}
                  itemsPerPage={tab === 'interfaces' ? interfacePageSize : pageSize}
                  onPageChange={tab === 'interfaces' ? setInterfacePage : setPage}
                  onItemsPerPageChange={s => { if (tab === 'interfaces') { setInterfacePageSize(s); setInterfacePage(1); } else { setPageSize(s); setPage(1); } }}
                  language={lang}
                  itemLabel={tab === 'interfaces' ? (zh ? '个接口' : 'interfaces') : undefined}
                  pageUnitLabel={tab === 'interfaces' ? (zh ? '接口/页' : 'interfaces/page') : undefined}
                  alwaysVisible
                  compactWhenSinglePage
                />
              </div>
            ) : (
              <VirtualDataTable rows={visibleRows} columns={genericColumns} getRowKey={(r, i) => r.id ?? i} language={lang} loading={loading} emptyTitle={zh ? '无匹配的数据记录' : 'No matching records found'} pagination={{ currentPage: tab === 'interfaces' ? interfacePage : page, totalItems: tab === 'interfaces' ? interfaceListMeta.total : totalForTab, itemsPerPage: tab === 'interfaces' ? interfacePageSize : pageSize, onPageChange: tab === 'interfaces' ? setInterfacePage : setPage, onItemsPerPageChange: s => { if (tab === 'interfaces') { setInterfacePageSize(s); setInterfacePage(1); } else { setPageSize(s); setPage(1); } }, itemLabel: tab === 'interfaces' ? (zh ? '个接口' : 'interfaces') : undefined, pageUnitLabel: tab === 'interfaces' ? (zh ? '接口/页' : 'interfaces/page') : undefined, alwaysVisible: true, compactWhenSinglePage: true }} />
            )}
          </div>
        )}
      </div>
      <CrudModal open={credImport.open} onClose={closeCredentialImport} title={zh ? '上传凭据' : 'Upload Credentials'} size="xl" language={lang} submitting={credImport.importing} submitLabel={credImport.importing ? (zh ? '导入中...' : 'Importing...') : (zh ? '确认导入' : 'Confirm import')} submitDisabled={!credImport.rows.length || credImport.errors.length > 0} onSubmit={importCredentialRows} footerExtra={<ActionButton icon={FileSpreadsheet} disabled={credTransferBusy.template} onClick={downloadCredentialImportTemplate}>{zh ? '下载双 Sheet 模板' : 'Download two-sheet template'}</ActionButton>}>
        <div className="space-y-4">
          <div className={`rounded-xl border px-4 py-3 text-sm ${credImport.errors.length ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-emerald-200 bg-emerald-50 text-emerald-700'}`}>
            {credImport.errors.length ? (zh ? `发现 ${credImport.errors.length} 个校验问题，请修正文件后重新上传` : `${credImport.errors.length} validation issue(s) found. Fix the file and upload again.`) : (zh ? `已识别 ${credImport.rows.length} 条凭据，确认后将写入凭据中心` : `${credImport.rows.length} credential(s) detected. Confirm to import them.`)}
          </div>
          {credImport.errors.length > 0 && <div className="max-h-36 overflow-y-auto rounded-xl border border-rose-100 bg-white p-3 text-xs text-rose-700">{credImport.errors.map((e, i) => <div key={`${e.sheet}-${e.row}-${i}`} className="py-0.5">[{e.sheet}] {zh ? `第 ${e.row} 行` : `Row ${e.row}`}: {e.message}</div>)}</div>}
          {CREDENTIAL_SHEET_DEFS.map(sheet => {
            const list = credImport.rows.filter(r => r.sheet === sheet.key);
            return (
              <div key={sheet.key} className="space-y-2">
                <div className="flex items-center justify-between text-xs font-semibold text-[#164e63]"><span>{sheet.name}</span><span>{list.length} {zh ? '条' : 'row(s)'}</span></div>
                {list.length > 0 ? (
                  <VirtualDataTable rows={list.slice(0, 100)} getRowKey={(r, i) => `${r.row}-${i}`} language={lang} density="compact" maxHeight={220} columns={sheet.columns.map(c => ({ key: c.key, header: c.label, renderCell: (item: CredentialImportRow) => { const v = String(item.values[c.key] || ''); return CREDENTIAL_SECRET_FIELDS.has(c.key) ? (v ? (zh ? '已填写' : 'Provided') : '-') : (v || '-'); } }))} />
                ) : <div className="rounded-lg border border-slate-200 px-3 py-3 text-xs text-slate-400">{zh ? '该 Sheet 没有可导入数据' : 'No importable data in this sheet'}</div>}
              </div>
            );
          })}
        </div>
      </CrudModal>
      <CrudModal open={siteImport.open} onClose={closeSiteImport} title={zh ? '导入站点' : 'Import sites'} size="xl" language={lang} submitting={siteImport.importing} submitLabel={siteImport.importing ? (zh ? '导入中...' : 'Importing...') : (zh ? '确认导入' : 'Confirm import')} submitDisabled={!siteImport.rows.length || siteImport.errors.length > 0} onSubmit={importSiteRows} footerExtra={<ActionButton icon={FileSpreadsheet} onClick={downloadSiteImportTemplate}>{zh ? '下载模板' : 'Download template'}</ActionButton>}>
        <div className="space-y-4">
          <div className={`rounded-xl border px-4 py-3 text-sm ${siteImport.errors.length ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-emerald-200 bg-emerald-50 text-emerald-700'}`}>
            {siteImport.errors.length ? `发现 ${siteImport.errors.length} 个校验问题，请修正文件后重新导入` : `已识别 ${siteImport.rows.length} 行站点数据，确认后将创建站点并自动生成站点编码`}
          </div>
          {siteImport.errors.length > 0 && <div className="max-h-36 overflow-y-auto rounded-xl border border-rose-100 bg-white p-3 text-xs text-rose-700">{siteImport.errors.map((e, i) => <div key={`${e.row}-${i}`}>第 {e.row} 行：{e.message}</div>)}</div>}
          {siteImport.rows.length > 0 && <VirtualDataTable rows={siteImport.rows} getRowKey={(_, i) => i} language={lang} density="compact" maxHeight={260} columns={SITE_IMPORT_COLUMNS.map(c => ({ key: c.key, header: c.header, renderCell: (r: SiteImportRow) => r[c.key] || '-' }))} />}
        </div>
      </CrudModal>
      <CrudModal open={modalOpen} onClose={() => { if (!saving) setModalOpen(false); }} title={zh ? `${editing ? '编辑' : '新建'}${TAB_LABELS[tab][0].replace(/(中心|管理)$/, '')}` : `${editing ? 'Edit Record' : 'New Record'} · ${TAB_LABELS[tab][1]}`} size="md" language={lang} submitting={saving} error={error} onSubmit={submit}>
        <div className={tab === 'credentials' ? 'grid grid-cols-1 gap-4 sm:grid-cols-2' : 'space-y-4'}>
          {tab === 'credentials' && !editing && isCliCredentialType(form.credential_type) && (
            <label className="flex cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs font-semibold text-slate-700 sm:col-span-2">
              <input type="checkbox" checked={form.enable_password_enabled === true} onChange={e => setForm(c => ({ ...c, enable_password_enabled: e.target.checked, enable_password: e.target.checked ? c.enable_password || '' : '' }))} className="h-4 w-4 accent-cyan-600" />
              {zh ? '包含 Cisco Enable 密码' : 'Cisco Enable password'}
            </label>
          )}
          {visibleFormFields.map(fd => {
            const opts = fd.key === 'site_id' ? siteOptions : fd.key === 'vrf_id' ? vrfOptions : fd.key === 'vlan_id' && tab === 'vlan-business' ? vlanBusinessOptions : fd.options;
            const isGeo = tab === 'sites' && ['country', 'state_province', 'city', 'district'].includes(fd.key);
            const isSystemSiteName = tab === 'sites' && fd.key === 'site_name' && Boolean(editing && isReservedSystemSite(editing));
            const contactKey = tab === 'sites' && SITE_CONTACT_FIELDS.includes(fd.key as SiteContactField) ? fd.key as SiteContactField : null;
            const fErr = contactKey ? fieldErrors[contactKey] : tab === 'credentials' ? fieldErrors[fd.key] : '';
            const rule = phoneRuleForCountry(selectedGeoCountry?.isoCode);
            const isCredSecret = tab === 'credentials' && ['old_password', 'old_enable_password', 'password', 'enable_password', 'snmp_community'].includes(fd.key);
            const updateContactErr = (nv: string) => {
              if (!contactKey) return;
              const orig = editing ? String(editing[contactKey] ?? '').trim() : '';
              setFieldErrors(p => ({ ...p, [contactKey]: editing && orig === nv.trim() ? '' : siteContactError(contactKey, nv, !editing || orig !== nv.trim(), zh, rule) }));
            };
            return (
              <div key={fd.key} className={tab === 'credentials' && !isCredSecret ? 'sm:col-span-2' : ''}>
                <label htmlFor={fd.type === 'password' ? `cmdb-secret-${fd.key}` : undefined} className="mb-1 block text-xs font-medium text-slate-600">
                  {zh ? fd.label : fd.labelEn}{fd.required && <span className="text-rose-500"> *</span>}
                  {fd.secretFlag && editing && <span className="ml-1 text-[10px] font-normal text-black/30">{zh ? '（留空保持不变）' : '(leave blank to keep)'}</span>}
                </label>
                {tab === 'vlan-business' && fd.key === 'vlan_id' && (
                  <div className="mb-2 space-y-2">
                    <div className="flex gap-2">
                      <input type="search" aria-label={zh ? '搜索 VLAN ID 或名称' : 'Search VLAN ID or name'} value={vlanCatalogState.searchInput} onChange={e => setVlanCatalogState(s => ({ ...s, searchInput: e.target.value }))} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); setVlanCatalogState(s => ({ ...s, query: s.searchInput.trim(), page: 1 })); } }} placeholder={zh ? '按 VLAN ID 或名称搜索' : 'Search by VLAN ID or name'} className="h-9 min-w-0 flex-1 rounded-xl border border-black/10 bg-white px-3 text-sm outline-none focus:border-[#06b6d4]/45" />
                      <button type="button" onClick={() => setVlanCatalogState(s => ({ ...s, query: s.searchInput.trim(), page: 1 }))} className="inline-flex h-9 shrink-0 items-center gap-1 rounded-xl border border-cyan-200 bg-cyan-50 px-3 text-xs font-semibold text-cyan-800"><Search size={13} />{zh ? '搜索' : 'Search'}</button>
                    </div>
                    {vlanCatalogState.loading && <p role="status" className="text-xs text-slate-500">{zh ? '正在加载 VLAN 选项...' : 'Loading VLAN options...'}</p>}
                    {vlanCatalogState.error && <div role="alert" className="flex items-center justify-between rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700"><span>{vlanCatalogState.error}</span><button type="button" onClick={() => setVlanCatalogState(s => ({ ...s, retryKey: s.retryKey + 1 }))} className="font-semibold underline">{zh ? '重试' : 'Retry'}</button></div>}
                    {!vlanCatalogState.loading && !vlanCatalogState.error && vlanCatalogTotalPages > 1 && (
                      <div className="flex items-center justify-end gap-2 text-xs text-slate-500">
                        <span>{vlanCatalogState.page} / {vlanCatalogTotalPages}</span>
                        <button type="button" disabled={vlanCatalogState.page <= 1} onClick={() => setVlanCatalogState(s => ({ ...s, page: Math.max(1, s.page - 1) }))} className="rounded border px-2 py-0.5 disabled:opacity-40">{zh ? '上一页' : 'Previous'}</button>
                        <button type="button" disabled={vlanCatalogState.page >= vlanCatalogTotalPages} onClick={() => setVlanCatalogState(s => ({ ...s, page: Math.min(vlanCatalogTotalPages, s.page + 1) }))} className="rounded border px-2 py-0.5 disabled:opacity-40">{zh ? '下一页' : 'Next'}</button>
                      </div>
                    )}
                  </div>
                )}
                {isGeo ? (
                  <SearchableGeoSelect
                    value={form[fd.key] ?? ''} options={geoSelectOptions[fd.key as keyof typeof geoSelectOptions]} allowCustom={fd.key === 'city' || fd.key === 'district'}
                    disabled={geoState.loading || Boolean(geoState.error) || (fd.key === 'state_province' && !selectedGeoCountry) || (fd.key === 'city' && (!selectedGeoCountry || (geoStates.length > 0 && !selectedGeoState))) || (fd.key === 'district' && (!selectedGeoCountry || !selectedGeoState || !selectedGeoCity))}
                    placeholder={geoState.loading ? '正在加载地理数据…' : `请选择${zh ? fd.label : fd.labelEn}`} emptyText={fd.key === 'city' && geoState.cityError ? geoState.cityError : '没有匹配的选项'}
                    onChange={next => {
                      if (fd.key === 'country') {
                        const nc = geoCatalog?.countries.find(c => matchesGeoValue(next, c.name, c.isoCode, countryDisplayName(c))), prevLocal = phoneLocalValue(form.contact_phone, rule);
                        setForm({ ...form, country: next, state_province: '', city: '', district: '', contact_phone: prevLocal ? composePhoneValue(prevLocal, phoneRuleForCountry(nc?.isoCode)) : '' });
                        setFieldErrors(p => ({ ...p, contact_phone: '' }));
                      } else if (fd.key === 'state_province') setForm({ ...form, state_province: next, city: '', district: '' });
                      else if (fd.key === 'city') setForm({ ...form, city: next, district: '' });
                      else setForm({ ...form, [fd.key]: next });
                    }}
                  />
                ) : fd.type === 'select' && opts ? (
                  <select value={form[fd.key] ?? ''} disabled={tab === 'vlan-business' && fd.key === 'vlan_id' && (vlanCatalogState.loading || Boolean(vlanCatalogState.error))} onChange={e => { const nv = e.target.value; if (tab === 'vlan-business' && fd.key === 'site_id') { setForm({ ...form, site_id: nv, vlan_id: '' }); setVlanCatalogState(s => ({ ...s, searchInput: '', query: '', page: 1, error: '' })); } else { const resetCisco = tab === 'credentials' && fd.key === 'credential_type' && !isCliCredentialType(nv); setForm({ ...form, [fd.key]: nv, ...(resetCisco ? { enable_password_enabled: false, enable_password: '' } : {}) }); } }} className="w-full rounded-xl border border-black/10 bg-white px-3 py-2 text-sm text-[#164e63] outline-none focus:border-[#06b6d4]/45">
                    {opts.map(o => <option key={o.value} value={o.value}>{zh ? o.label : (o.labelEn || o.label)}</option>)}
                  </select>
                ) : fd.key === 'contact_phone' && tab === 'sites' ? (
                  <div className={`flex items-center rounded-xl border bg-white ${fErr ? 'border-rose-400' : 'border-black/10'}`}>
                    <span className="select-none border-r border-black/10 px-3 text-sm text-[#164e63]">+{rule.callingCode}</span>
                    <input type="tel" value={phoneLocalValue(form.contact_phone, rule)} placeholder={fd.placeholder} maxLength={rule.maxDigits} inputMode="tel" onChange={e => { const nv = composePhoneValue(e.target.value, rule); setForm({ ...form, contact_phone: nv }); updateContactErr(nv); }} onBlur={() => updateContactErr(String(form.contact_phone ?? ''))} className="w-full rounded-r-xl bg-transparent px-3 py-2 text-sm text-[#164e63] outline-none" />
                  </div>
                ) : fd.type === 'password' ? (
                  <PasswordInputField id={`cmdb-secret-${fd.key}`} value={form[fd.key] ?? ''} placeholder={fd.placeholder} maxLength={fd.maxLength} required={fd.required && !editing} autoComplete="new-password" aria-invalid={Boolean(fErr)} visible={Boolean(visiblePasswordFields[fd.key])} onVisibilityChange={v => setVisiblePasswordFields(p => ({ ...p, [fd.key]: v }))} onChange={e => setForm({ ...form, [fd.key]: e.target.value })} showPasswordLabel={zh ? '显示密码' : 'Show Password'} hidePasswordLabel={zh ? '隐藏密码' : 'Hide Password'} className={fErr ? 'border-rose-400' : 'border-black/10'} />
                ) : (
                  <input type={fd.type || 'text'} value={form[fd.key] ?? ''} readOnly={isSystemSiteName} placeholder={fd.placeholder} maxLength={fd.maxLength} inputMode={fd.inputMode} autoComplete="off" onChange={e => { setForm({ ...form, [fd.key]: e.target.value }); updateContactErr(e.target.value); }} onBlur={() => updateContactErr(String(form[fd.key] ?? ''))} className={`w-full rounded-xl border bg-white px-3 py-2 text-sm text-[#164e63] outline-none ${fErr ? 'border-rose-400' : 'border-black/10 focus:border-[#06b6d4]/45'}`} />
                )}
                {isSystemSiteName && <p className="mt-1 text-xs text-slate-500">{zh ? '系统默认站点名称固定。请新建站点用于分配设备。' : 'The system default site has a fixed name. Create a site to assign devices to it.'}</p>}
                {fErr && <div className="mt-1 flex items-start gap-1 text-[11px] text-rose-500" role="alert"><ShieldAlert size={12} className="mt-0.5 shrink-0" /><span>{fErr}</span></div>}
              </div>
            );
          })}
          {tab === 'sites' && geoState.error && <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">{geoState.error}</div>}
        </div>
      </CrudModal>
      <CrudModal open={Boolean(interfaceProfileModal)} onClose={() => setInterfaceProfileModal(null)} title={zh ? '编辑接口监控配置' : 'Edit interface monitoring profile'} description={interfaceProfileModal ? `${interfaceProfileModal.row.device_hostname || interfaceProfileModal.row.device_ip || '—'} · ${interfaceProfileModal.row.interface_name || '—'}` : undefined} size="md" language={lang} submitting={interfaceProfileSaving} submitLabel={interfaceProfileSaving ? (zh ? '保存中...' : 'Saving...') : (zh ? '保存配置' : 'Save profile')} error={interfaceProfileError || interfaceProfileFieldErrors.form || null} onSubmit={submitInterfaceProfile}>
        <SchemaForm fields={interfaceProfileFields} values={interfaceProfileForm} onChange={next => { setInterfaceProfileForm(next); setInterfaceProfileFieldErrors({}); setInterfaceProfileError(''); }} errors={interfaceProfileFieldErrors} language={lang} columns={2} />
      </CrudModal>
      <CrudModal open={Boolean(vlanDetailRow)} onClose={closeVlanDetails} title={vlanDetailRow ? `VLAN ${vlanDetailRow.vlan_id} · ${vlanDetailRow.name || (zh ? '完整明细' : 'Details')}` : ''} description={vlanDetailRow ? ([vlanDetailRow.device_hostname, vlanDetailRow.device_ip, vlanDetailRow.site_name].filter(Boolean).join(' · ') || (zh ? '未关联设备或站点' : 'No associated device or site')) : undefined} size="xl" language={lang} hideSubmit>
        {vlanDetailRow && (
          <div className="space-y-4">
            {vlanDetailLoading && <div role="status" className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-12 text-center text-sm text-slate-500">{zh ? '正在加载 VLAN 明细…' : 'Loading VLAN details...'}</div>}
            {vlanDetailError && (
              <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-6 text-sm text-rose-800">
                <p className="font-semibold">{vlanDetailError.status === 403 ? (zh ? '当前账号无权查看该 VLAN 明细。' : 'You do not have permission to view this VLAN’s details.') : vlanDetailError.status === 401 ? (zh ? '登录状态已失效，请重新登录后重试。' : 'Your session has expired. Sign in again and retry.') : (zh ? 'VLAN 明细加载失败。' : 'Could not load VLAN details.')}</p>
                {vlanDetailError.message && <p className="mt-1 break-words text-xs text-rose-700">{vlanDetailError.message}</p>}
                <button type="button" onClick={() => void loadVlanDetails(vlanDetailRow, true)} className="mt-3 rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-800 hover:bg-rose-100">{zh ? '重试' : 'Retry'}</button>
              </div>
            )}
            {!vlanDetailLoading && !vlanDetailError && (
              <>
                <dl className="grid gap-x-5 gap-y-2.5 rounded-2xl border border-slate-200/80 bg-slate-50/70 p-4 sm:grid-cols-2 lg:grid-cols-4">
                  {[[zh ? '站点' : 'Site', vlanDetailRow.site_name], ['VRF', vlanDetailRow.vrf_name], [zh ? '状态' : 'Status', vlanDetailRow.status], [zh ? '网段' : 'Prefixes', splitVlanValues(vlanDetailRow.prefixes).join(' · ')], [zh ? '网关 IP' : 'Gateway IP', vlanDetailRow.gateway], [zh ? 'SVI 三层接口' : 'SVI interfaces', splitVlanValues(vlanDetailRow.svi_interfaces, /[,;\n]+/).join(' · ')], [zh ? '业务系统' : 'Business systems', splitVlanValues(vlanDetailRow.business_systems).join(' · ')], [zh ? '端口 / 设备' : 'Ports / Devices', `${vlanDetailRow.port_count ?? 0} / ${vlanDetailRow.device_count ?? 0}`]].filter(([, v]) => String(v ?? '').trim()).map(([k, v]) => (
                    <div key={String(k)} className="min-w-0"><dt className="text-[10px] font-semibold text-slate-400">{k}</dt><dd className="mt-0.5 truncate text-xs text-slate-700">{String(v)}</dd></div>
                  ))}
                </dl>
                {vlanDetailRows.length ? isMobile ? (
                  <MobileCardList>
                    {vlanDetailRows.map((i, idx) => (
                      <MobileCard
                        key={`${i.source}-${i.device_hostname}-${i.interface_name}-${i.ip_address}-${idx}`}
                        title={i.device_hostname || i.device_ip || '—'}
                        subtitle={i.interface_name ? <span className="font-mono">{i.interface_name}</span> : undefined}
                        badge={<span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-semibold text-slate-600">{String(i.source || '—').toUpperCase()}</span>}
                      >
                        {i.device_ip && <MobileCardField label={zh ? '设备 IP' : 'Device IP'} value={<span className="font-mono">{i.device_ip}</span>} />}
                        {i.description && <MobileCardField label={zh ? '接口描述' : 'Description'} value={i.description} />}
                        {i.ip_address && <MobileCardField label={zh ? 'IP 地址' : 'IP address'} value={<span className="font-mono">{i.ip_address}</span>} />}
                        {i.mac_address && <MobileCardField label={zh ? 'MAC 地址' : 'MAC address'} value={<span className="font-mono">{formatMacAddress(i.mac_address)}</span>} />}
                        {i.last_updated && <MobileCardField label={zh ? '来源时间' : 'Collected at'} value={formatDateCell(i.last_updated, zh) || '—'} />}
                      </MobileCard>
                    ))}
                  </MobileCardList>
                ) : <VirtualDataTable rows={vlanDetailRows} columns={vlanDetailColumns} getRowKey={(i, idx) => `${i.source}-${i.device_hostname}-${i.interface_name}-${i.ip_address}-${idx}`} language={lang} density="compact" maxHeight={380} exportFilename={`cmdb-vlan-${vlanDetailRow.vlan_id}-details`} /> : <div className="rounded-xl border border-dashed border-slate-200 px-4 py-12 text-center text-sm text-slate-400">{zh ? '暂无接口或 ARP/MAC 明细' : 'No interface or ARP/MAC details'}</div>}
              </>
            )}
          </div>
        )}
      </CrudModal>
      <CrudModal open={Boolean(deviceListModal)} onClose={() => setDeviceListModal(null)} title={deviceListModal ? `${deviceListModal.credentialName} · ${zh ? '关联设备' : 'Associated Devices'}` : ''} size="lg" language={lang} hideSubmit cancelLabel={zh ? '关闭' : 'Close'}>
        {deviceListModal && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-0 flex-1">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                <input
                  type="search"
                  value={deviceListState.qInput}
                  onChange={e => setDeviceListState(s => ({ ...s, qInput: e.target.value }))}
                  onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); setDeviceListState(s => ({ ...s, q: s.qInput.trim(), page: 1 })); } }}
                  placeholder={zh ? '搜索主机名或 IP…' : 'Search hostname or IP…'}
                  aria-label={zh ? '搜索关联设备' : 'Search associated devices'}
                  className="h-10 w-full rounded-lg border border-slate-200 bg-white pl-9 pr-3 text-xs text-slate-700 outline-none focus:border-blue-500 sm:h-9"
                />
              </div>
              <button type="button" onClick={() => setDeviceListState(s => ({ ...s, q: s.qInput.trim(), page: 1 }))} className="inline-flex h-10 shrink-0 items-center gap-1 rounded-lg border border-blue-200 bg-white px-3 text-xs font-medium text-blue-700 hover:bg-blue-50 sm:h-9">
                <Search size={13} />{zh ? '搜索' : 'Search'}
              </button>
              {deviceListState.q && (
                <button type="button" onClick={() => setDeviceListState(s => ({ ...s, qInput: '', q: '', page: 1 }))} className="h-10 shrink-0 rounded-lg border border-slate-200 bg-white px-2.5 text-xs text-slate-500 hover:text-slate-800 sm:h-9">{zh ? '重置' : 'Reset'}</button>
              )}
            </div>
            {deviceListState.error && (
              <div role="alert" className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                <span>{deviceListState.error}</span>
                <button type="button" onClick={() => setDeviceListState(s => ({ ...s, reloadKey: s.reloadKey + 1 }))} className="font-semibold underline">{zh ? '重试' : 'Retry'}</button>
              </div>
            )}
            {isMobile ? (
              <div className="space-y-3">
                {deviceListState.loading ? (
                  <div className="py-10 text-center text-xs text-slate-400">{zh ? '加载中…' : 'Loading…'}</div>
                ) : deviceListState.items.length === 0 ? (
                  <div className="py-10 text-center text-xs text-slate-400">{zh ? '没有匹配的关联设备' : 'No matching bound devices'}</div>
                ) : (
                  <MobileCardList>
                    {deviceListState.items.map((d: any, i: number) => {
                      const r = d.binding_role, isSnmp = r === 'snmp', isPriv = r === 'admin', canManage = !isSnmp && isAdministrator;
                      const roleLabel = r === 'snmp' ? 'SNMP' : r === 'admin' ? (zh ? '特权账号' : 'Privileged') : (zh ? '普通账号' : 'Normal');
                      return (
                        <MobileCard
                          key={String(d.id ?? i)}
                          title={d.hostname || d.ip_address || d.id}
                          subtitle={<span className="font-mono">{d.ip_address || '—'}</span>}
                          badge={<span className="inline-flex items-center gap-1.5 text-xs"><span className={`h-1.5 w-1.5 rounded-full ${isSnmp ? 'bg-violet-500' : isPriv ? 'bg-rose-500' : 'bg-sky-500'}`} />{roleLabel}</span>}
                          actions={(
                            <button
                              type="button"
                              onClick={() => {
                                if (canManage) {
                                  setBindingModal({ credentialId: deviceListModal.credentialId, credentialName: deviceListModal.credentialName, deviceId: String(d.id || ''), deviceName: String(d.hostname || d.ip_address || d.id || ''), bindingRole: isPriv ? 'admin' : 'normal' });
                                  setBindingAction('replace');
                                  setBindingError('');
                                  setReplacementCredentialId('');
                                } else {
                                  setDeviceListModal(null);
                                  navigate('/assets/network-devices');
                                }
                              }}
                              className="inline-flex min-h-[38px] items-center rounded-md border border-slate-200 px-3 text-xs font-medium text-blue-700 hover:bg-blue-50"
                            >
                              {canManage ? (zh ? '管理' : 'Manage') : (zh ? '查看' : 'View')}
                            </button>
                          )}
                        />
                      );
                    })}
                  </MobileCardList>
                )}
                <Pagination
                  currentPage={deviceListState.page}
                  totalItems={deviceListState.total}
                  itemsPerPage={CREDENTIAL_DEVICES_PAGE_SIZE}
                  onPageChange={nextPage => setDeviceListState(s => ({ ...s, page: nextPage }))}
                  language={lang}
                  alwaysVisible
                  compactWhenSinglePage
                />
              </div>
            ) : (
            <VirtualDataTable
              rows={deviceListState.items}
              getRowKey={(d: any, i) => String(d.id ?? i)}
              language={lang}
              density="compact"
              loading={deviceListState.loading}
              maxHeight={360}
              emptyTitle={zh ? '没有匹配的关联设备' : 'No matching bound devices'}
              columns={[
                { key: 'hostname', header: zh ? '主机名' : 'Hostname', renderCell: (d: any) => <span className="font-medium text-slate-800">{d.hostname || d.ip_address || d.id}</span> },
                { key: 'ip_address', header: zh ? '管理 IP' : 'Management IP', className: 'font-mono text-xs text-slate-600', renderCell: (d: any) => d.ip_address || '—' },
                { key: 'binding_role', header: zh ? '绑定角色' : 'Role', renderCell: (d: any) => { const r = d.binding_role; return <span className="inline-flex items-center gap-1.5 text-xs"><span className={`h-1.5 w-1.5 rounded-full ${r === 'snmp' ? 'bg-violet-500' : r === 'admin' ? 'bg-rose-500' : 'bg-sky-500'}`} />{r === 'snmp' ? 'SNMP' : r === 'admin' ? (zh ? '特权账号' : 'Privileged') : (zh ? '普通账号' : 'Normal')}</span>; } },
                {
                  key: '_actions', header: zh ? '操作' : 'Actions', align: 'right', isAction: true, width: 96,
                  renderCell: (d: any) => {
                    const isSnmp = d.binding_role === 'snmp', isPriv = d.binding_role === 'admin', canManage = !isSnmp && isAdministrator;
                    return (
                      <button
                        type="button"
                        onClick={() => {
                          if (canManage) {
                            setBindingModal({ credentialId: deviceListModal.credentialId, credentialName: deviceListModal.credentialName, deviceId: String(d.id || ''), deviceName: String(d.hostname || d.ip_address || d.id || ''), bindingRole: isPriv ? 'admin' : 'normal' });
                            setBindingAction('replace');
                            setBindingError('');
                            setReplacementCredentialId('');
                          } else {
                            setDeviceListModal(null);
                            navigate('/assets/network-devices');
                          }
                        }}
                        className="rounded-md border border-slate-200 px-2 py-1 text-xs font-medium text-blue-700 hover:bg-blue-50"
                      >
                        {canManage ? (zh ? '管理' : 'Manage') : (zh ? '查看' : 'View')}
                      </button>
                    );
                  },
                },
              ]}
              pagination={{
                currentPage: deviceListState.page,
                totalItems: deviceListState.total,
                itemsPerPage: CREDENTIAL_DEVICES_PAGE_SIZE,
                onPageChange: nextPage => setDeviceListState(s => ({ ...s, page: nextPage })),
                alwaysVisible: true,
                compactWhenSinglePage: true,
              }}
            />
            )}
          </div>
        )}
      </CrudModal>
      <CrudModal open={Boolean(bindingModal)} onClose={() => { if (!bindingSaving) { setBindingModal(null); setBindingError(''); } }} title={zh ? '管理设备凭据绑定' : 'Manage device credential binding'} description={bindingModal ? `${bindingModal.deviceName} · ${bindingModal.bindingRole === 'admin' ? (zh ? '特权账号' : 'Privileged account') : (zh ? '普通账号' : 'Normal account')}` : undefined} size="md" language={lang} submitting={bindingSaving} error={bindingError || null} submitDisabled={bindingAction === 'replace' && !replacementCredentialId} submitLabel={bindingAction === 'replace' ? (zh ? '确认替换' : 'Confirm replace') : (zh ? '确认解除' : 'Confirm unbind')} onSubmit={submitBindingChange}>
        {bindingModal && (
          <div className="space-y-4">
            <div className="grid gap-2 sm:grid-cols-2">
              {(['replace', 'unbind'] as const).map(mode => (
                <button key={mode} type="button" onClick={() => { setBindingAction(mode); setBindingError(''); }} className={`rounded-2xl border p-3 text-left text-sm font-semibold ${bindingAction === mode ? 'border-cyan-400 bg-cyan-50 text-cyan-800' : 'border-slate-200 bg-white text-slate-600'}`}>
                  {mode === 'replace' ? (zh ? '替换为新凭据' : 'Replace credential') : (zh ? '解除绑定' : 'Unbind credential')}
                </button>
              ))}
            </div>
            {bindingAction === 'replace' && (
              <select value={replacementCredentialId} onChange={e => setReplacementCredentialId(e.target.value)} className="h-10 w-full rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-700">
                <option value="">{zh ? '请选择凭据' : 'Select a credential'}</option>
                {rows.filter(c => { const id = String(c.id || ''), r = String(c.account_role || 'unbound').toLowerCase(); return Boolean(id) && id !== bindingModal.credentialId && (bindingModal.bindingRole === 'admin' ? r !== 'normal' : r !== 'admin'); }).map(c => <option key={c.id} value={c.id}>{c.credential_name || c.id} · {c.username || '-'} · {getAccountRoleLabel(c.account_role || 'unbound')}</option>)}
              </select>
            )}
            <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-3 text-xs text-amber-900">
              {bindingAction === 'replace' ? (zh ? '注意：本操作只修改 Nexora 中的设备—凭据绑定，不会登录设备或修改密码。' : 'This changes only the Nexora binding and does not log in to the device.') : (zh ? '注意：解除后设备进入独立凭据管理，当前凭据保留。' : 'After unbinding, the device uses independent credentials while keeping the current credential.')}
            </div>
          </div>
        )}
      </CrudModal>
      <CrudModal open={Boolean(confirmDelete)} onClose={() => { if (!deleting) { setConfirmDelete(null); setDeleteError(''); } }} title={zh ? '确认删除' : 'Confirm Delete'} size="sm" language={lang} submitting={deleting} submitLabel={deleting ? (zh ? '删除中…' : 'Deleting…') : (zh ? '删除' : 'Delete')} error={deleteError || null} onSubmit={doDelete}>
        <div className="space-y-4">
          <p className="text-sm text-slate-600">{zh ? '此操作不可撤销，确定要删除该记录吗？' : 'This action cannot be undone. Are you sure you want to delete this record?'}</p>
          {tab === 'sites' && confirmDelete && (
            <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-3">
              <div className="text-xs font-semibold text-amber-900">{zh ? '如站点仍被引用，请先选择迁移目标' : 'If this site is referenced, select a replacement site first'}</div>
              <select value={siteReplacementId} onChange={e => setSiteReplacementId(e.target.value)} className="mt-2 h-10 w-full rounded-xl border border-amber-200 bg-white px-3 text-sm">
                <option value="">{zh ? '不迁移，直接尝试删除' : 'No replacement; try direct deletion'}</option>
                {sites.filter(s => s.id !== confirmDelete.id).map(s => <option key={s.id} value={s.id}>{s.site_code} · {s.site_name}</option>)}
              </select>
            </div>
          )}
        </div>
      </CrudModal>
    </div>
  );
};

export default CmdbManagementTab;

