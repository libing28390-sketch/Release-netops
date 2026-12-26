/** Required identifiers for new asset entry; collected hardware identity stays optional. */
export type AssetRequiredField = 'asset_tag' | 'management_ip' | 'hostname' | 'device_category';

export const getMissingAssetRequiredFields = (
  asset: {
    asset_type?: unknown;
    asset_tag?: unknown;
    management_ip?: unknown;
    hostname?: unknown;
    device_category?: unknown;
    connection_method?: unknown;
  },
  options?: { requireManagementIp?: boolean },
): AssetRequiredField[] => {
  const isDumb = String(asset.asset_type ?? '').trim() === 'dumb_device';
  if (isDumb) {
    const method = String(asset.connection_method ?? 'icmp_only').trim().toLowerCase();
    const fields: AssetRequiredField[] = method === 'none'
      ? ['asset_tag', 'hostname', 'device_category']
      : ['asset_tag', 'hostname', 'device_category', 'management_ip'];
    return fields.filter((field) => !String(asset[field] ?? '').trim());
  }
  const requireManagementIp = options?.requireManagementIp ?? true;
  const fields: readonly AssetRequiredField[] = requireManagementIp
    ? ['asset_tag', 'management_ip']
    : ['asset_tag'];
  return fields.filter((field) => !String(asset[field] ?? '').trim());
};

export const assetRequiredFieldLabel = (field: AssetRequiredField, language: string): string => {
  const zh = language === 'zh';
  switch (field) {
    case 'asset_tag':
      return zh ? '资产编号' : 'Asset Tag';
    case 'management_ip':
      return zh ? '设备 IP' : 'Management IP';
    case 'hostname':
      return zh ? '设备名称' : 'Device Name';
    case 'device_category':
      return zh ? '外设类型' : 'Peripheral Type';
  }
};
