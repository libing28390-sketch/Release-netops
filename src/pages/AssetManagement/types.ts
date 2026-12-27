import type { SessionUser } from '../../types';
import type { AssetChassisMember } from '../../components/AssetChassisMembers';

export type SshAlgorithmProfile = 'auto' | 'modern' | 'legacy_compat' | 'legacy_break_glass';

export interface WebAccessProfile {
  id?: string;
  asset_id?: string;
  profile_name: string;
  /** Optional target override. Empty values continue to use the asset management IP. */
  target_host?: string;
  scheme: 'http' | 'https';
  port: number | string;
  path: string;
  enabled: boolean;
  credential_mode?: 'inherit_asset' | 'independent';
  normal_allowed?: boolean;
  privileged_allowed?: boolean;
  normal_username?: string;
  normal_password?: string;
  normal_password_set?: boolean;
  admin_username?: string;
  admin_password?: string;
  admin_password_set?: boolean;
  credential_id?: string;
  admin_credential_id?: string;
  created_at?: string;
  updated_at?: string;
}

export type RemoteDesktopProtocol = 'rdp' | 'vnc';
export type RemoteDesktopSecurityMode = 'any' | 'nla' | 'tls' | 'rdp';

export interface RemoteDesktopProfile {
  id?: string;
  asset_id?: string;
  protocol: RemoteDesktopProtocol;
  profile_name: string;
  /** Optional target override. Empty values continue to use the asset management IP. */
  target_host?: string;
  port: number;
  enabled: boolean;
  normal_credential_id?: string | null;
  admin_credential_id?: string | null;
  rdp_domain?: string | null;
  rdp_security_mode?: RemoteDesktopSecurityMode;
  rdp_cert_fingerprint?: string;
}

export interface AssetPlacement {
  id: string;
  asset_id: string;
  rack_id: string;
  rack_code: string;
  rack_name: string;
  rack_site_id: string;
  rack_site_code: string;
  rack_site_name: string;
  rack_location_id?: string;
  rack_location_name?: string;
  rack_room?: string;
  rack_row?: string;
  rack_mount_form?: string;
  rack_ip_rating?: string;
  device_type_id: string;
  start_u: number | null;
  end_u: number | null;
  height_u: number | null;
  position: string;
  mount_kind: string;
  placement_status: string;
  placement_source: string;
  dimension_status: string;
  location_note: string;
  model_key: string;
  status: string;
  serial_number: string;
}

export interface Asset {
  id: string;
  asset_type: string;
  asset_tag: string;
  serial_number: string;
  vendor: string;
  model: string;
  hostname: string;
  site_id: string;
  site_name?: string;
  site_code?: string;
  rack: string;
  rack_id?: string | null;
  rack_unit: string;
  rack_location_status?: string;
  u_height?: number;
  planned_start_u?: number | null;
  management_ip: string;
  business_ip: string;
  mac_address?: string;
  physical_location?: string;
  device_role: string;
  vlan: string;
  uplink_switch: string;
  uplink_port: string;
  status: string;
  online_status?: 'online' | 'offline' | 'pending' | string;
  lifecycle_status: string;
  onboarding_status?: string;
  asset_origin?: 'new' | 'legacy';
  purchase_date: string;
  warranty_expiry: string;
  department: string;
  notes: string;
  platform: string;
  connection_method: string;
  ssh_algorithm_profile?: SshAlgorithmProfile;
  username: string;
  snmp_community: string;
  snmp_port: string;
  /** Master switch for all SNMP collection initiated for this device. */
  snmp_collection_enabled?: boolean;
  snmp_optical_power_mode?: 'auto' | 'on' | 'off';
  snmp_credential_id?: string;
  /** Vault credential name accepted by asset import; IDs remain supported via snmp_credential_id. */
  snmp_credential_name?: string;
  snmp_community_set?: boolean;
  created_at: string;
  updated_at: string;
  device_id?: string;
  tags?: Array<{id: string; category: string; value: string; label: string; label_zh: string; color: string; code?: string;}>;
  tag_ids?: string[];
  admin_username?: string;
  normal_username?: string;
  management_port?: number;
  winrm_enabled?: boolean;
  winrm_port?: number;
  winrm_auth_mode?: 'ntlm' | 'basic';
  winrm_tls_mode?: 'verify_ca' | 'pin_fingerprint' | 'insecure_lab';
  winrm_cert_fingerprint?: string;
  is_managed?: number;
  takeover_error?: string;
  device_category?: string;
  function?: string;
  zone?: string;
  power_watts?: number | string;
  placement?: AssetPlacement | null;
  web_profiles?: WebAccessProfile[];
  remote_desktop_profiles?: RemoteDesktopProfile[];
  chassis_members?: AssetChassisMember[];
  serial_number_source?: string;
}

export interface AssetSummary {
  total: number;
  by_type: Record<string, number>;
  by_status: Record<string, number>;
  by_severity: Record<'critical' | 'major' | 'warning' | 'healthy', number>;
  by_vendor: Record<string, number>;
  by_site: Record<string, number>;
  by_department: Record<string, number>;
  warranty_expiring_soon: number;
}

export interface AssetManagementTabProps { language: string; t: (key: string) => string; setActiveTab?: (tab: string) => void; currentUser?: Pick<SessionUser, 'role'>;}

