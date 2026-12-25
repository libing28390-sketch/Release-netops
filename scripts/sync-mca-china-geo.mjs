/**
 * Sync official China 3-level administrative divisions (Province -> City -> County/District)
 * from the Ministry of Civil Affairs (民政部 · 中国国家地名信息库):
 * https://dmfw.mca.gov.cn/XzqhVersionPublish.html
 *
 * Outputs:
 * - public/data/geo/cities/CN.json
 * - public/data/geo/districts/CN.json
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const GEO_ROOT = path.join(ROOT, 'public', 'data', 'geo');
const RAW_PATH = path.join(GEO_ROOT, 'mca-china-raw.json');

const PREFIX_TO_ISO = {
  '11': 'BJ', '12': 'TJ', '13': 'HE', '14': 'SX', '15': 'NM',
  '21': 'LN', '22': 'JL', '23': 'HL', '31': 'SH', '32': 'JS',
  '33': 'ZJ', '34': 'AH', '35': 'FJ', '36': 'JX', '37': 'SD',
  '41': 'HA', '42': 'HB', '43': 'HN', '44': 'GD', '45': 'GX',
  '46': 'HI', '50': 'CQ', '51': 'SC', '52': 'GZ', '53': 'YN',
  '54': 'XZ', '61': 'SN', '62': 'GS', '63': 'QH', '64': 'NX',
  '65': 'XJ', '71': 'TW', '81': 'HK', '82': 'MO',
};

const MUNICIPALITIES = new Set(['BJ', 'TJ', 'SH', 'CQ']);

const HK_DISTRICTS = [
  '中西区', '湾仔区', '东区', '南区', '油尖旺区', '深水埗区', '九龙城区', '黄大仙区', '观塘区',
  '葵青区', '荃湾区', '屯门区', '元朗区', '北区', '大埔区', '沙田区', '西贡区', '离岛区',
];

const MO_DISTRICTS = [
  '花地玛堂区', '花王堂区', '望德堂区', '大堂区', '风顺堂区', '嘉模堂区', '圣方济各堂区', '路氹填海区',
];

const TW_CITIES = [
  '台北市', '新北市', '桃园市', '台中市', '台南市', '高雄市',
  '基隆市', '新竹市', '嘉义市', '新竹县', '苗栗县', '彰化县',
  '南投县', '云林县', '嘉义县', '屏东县', '宜兰县', '花莲县',
  '台东县', '澎湖县', '金门县', '连江县',
];

function resolveStateIso(prov) {
  const prefix = String(prov.code || '').slice(0, 2);
  if (PREFIX_TO_ISO[prefix]) return PREFIX_TO_ISO[prefix];
  if (String(prov.name || '').includes('台湾')) return 'TW';
  if (String(prov.name || '').includes('香港')) return 'HK';
  if (String(prov.name || '').includes('澳门')) return 'MO';
  return '';
}

const raw = JSON.parse(fs.readFileSync(RAW_PATH, 'utf8'));
const provinces = raw?.data?.children || [];

const cities = [];
const districts = [];

for (const prov of provinces) {
  const stateCode = resolveStateIso(prov);
  if (!stateCode) continue;
  const children = Array.isArray(prov.children) ? prov.children : [];

  if (MUNICIPALITIES.has(stateCode)) {
    // Municipalities: City = Municipality name, Districts = all official Level-3 districts/counties
    cities.push({
      name: prov.name,
      stateCode,
      countryCode: 'CN',
      adcode: String(prov.code || '').slice(0, 6),
    });
    for (const dist of children) {
      districts.push({
        name: dist.name,
        displayName: dist.name,
        pinyin: '',
        cityName: prov.name,
        stateCode,
        countryCode: 'CN',
        adcode: String(dist.code || '').slice(0, 6),
      });
    }
    continue;
  }

  if (stateCode === 'HK') {
    cities.push({ name: '香港特别行政区', stateCode: 'HK', countryCode: 'CN', adcode: '810000' });
    for (const d of HK_DISTRICTS) {
      districts.push({ name: d, displayName: d, pinyin: '', cityName: '香港特别行政区', stateCode: 'HK', countryCode: 'CN' });
    }
    continue;
  }

  if (stateCode === 'MO') {
    cities.push({ name: '澳门特别行政区', stateCode: 'MO', countryCode: 'CN', adcode: '820000' });
    for (const d of MO_DISTRICTS) {
      districts.push({ name: d, displayName: d, pinyin: '', cityName: '澳门特别行政区', stateCode: 'MO', countryCode: 'CN' });
    }
    continue;
  }

  if (stateCode === 'TW') {
    for (const c of TW_CITIES) {
      cities.push({ name: c, stateCode: 'TW', countryCode: 'CN', adcode: '710000' });
    }
    continue;
  }

  // Standard provinces & autonomous regions
  for (const city of children) {
    cities.push({
      name: city.name,
      stateCode,
      countryCode: 'CN',
      adcode: String(city.code || '').slice(0, 6),
    });
    const subDistricts = Array.isArray(city.children) ? city.children : [];
    for (const dist of subDistricts) {
      districts.push({
        name: dist.name,
        displayName: dist.name,
        pinyin: '',
        cityName: city.name,
        stateCode,
        countryCode: 'CN',
        adcode: String(dist.code || '').slice(0, 6),
      });
    }
  }
}

fs.mkdirSync(path.join(GEO_ROOT, 'cities'), { recursive: true });
fs.mkdirSync(path.join(GEO_ROOT, 'districts'), { recursive: true });

fs.writeFileSync(path.join(GEO_ROOT, 'cities', 'CN.json'), `${JSON.stringify(cities)}\n`, 'utf8');
fs.writeFileSync(path.join(GEO_ROOT, 'districts', 'CN.json'), `${JSON.stringify(districts)}\n`, 'utf8');

console.log(`Synced official MCA China divisions: ${provinces.length} provinces, ${cities.length} cities, ${districts.length} districts/counties.`);
