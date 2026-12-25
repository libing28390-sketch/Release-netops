import type { Device } from '../../types';

export type StepId = 1 | 2 | 3 | 4;

export interface ScenarioVariable {
  key: string;
  label?: string;
  label_zh?: string;
  required?: boolean;
  type?: string;
  placeholder?: string;
  platform_hints?: Record<string, string>;
}

export interface AutomationScenario {
  id: string;
  icon?: string;
  risk: 'low' | 'medium' | 'high';
  name: string;
  name_zh?: string;
  description: string;
  description_zh?: string;
  supported_platforms?: string[];
  default_platform?: string;
  variables?: ScenarioVariable[];
  category?: string;
}

export interface QuickPlaybookPreview { pre_check?: string[]; execute?: string[]; post_check?: string[]; rollback?: string[];}

export interface QuickQuerySkippedDevice {
  device_id: string;
  hostname: string;
  ip_address?: string;
  platform?: string;
  reason: string;
  source?: string;
  runtime_detected?: boolean;
}

export interface QuickQueryRunOptions {
  targetDeviceIds?: string[];
  skippedDevices?: QuickQuerySkippedDevice[];
  actionCode?: string;
  onComplete?: (summary: { hasDeviceError: boolean }) => void;
}

export interface QuickOpsUnsupportedDevice {
  device_id: string;
  hostname: string;
  reason: string;
  error_snippet?: string;
  source: string;
  status?: string;
  runtime_detected: boolean;
  observed_at?: string;
  expires_at?: string;
}

export interface QuickOpsActionCapability {
  operational_category: string;
  action_code: string;
  group: 'net' | 'route' | 'sys' | string;
  icon: string;
  label_zh: string;
  label_en: string;
  channel: 'cli' | 'snmp' | string;
  support_status: 'all' | 'partial' | 'none';
  supported_count: number;
  total_count: number;
  supported_device_ids: string[];
  unsupported_devices: QuickOpsUnsupportedDevice[];
  sample_command: string;
  commands_by_device: Record<string, string>;
  sources: string[];
  runtime_detected: boolean;
}

export interface QuickOpsPublishedCommand {
  command: string;
  action_code: string;
  name_zh: string;
  name_en: string;
  supported_device_ids: string[];
  supported_count: number;
  total_count: number;
}

export interface QuickOpsCapabilitiesData {
  devices: Array<{
    id: string;
    hostname: string;
    ip_address: string;
    platform: string;
    profile_platform_code: string;
    role: string;
    is_server: boolean;
    registry_bound: boolean;
  }>;
  actions: QuickOpsActionCapability[];
  published_commands: QuickOpsPublishedCommand[];
  runtime_capability_count: number;
}

export interface QuickQueryTable { category: any; records: Record<string, any>[]; columns: string[]; deviceResults?: QuickQueryDeviceProvenance[];}

export interface QuickQueryDeviceProvenance {
  device_id: string;
  hostname: string;
  ip_address: string;
  platform: string;
  request_status: 'success' | 'failed' | 'skipped';
  skip_reason?: string;
  parser?: string;
  parser_platform?: string;
  source?: string;
  command_source?: string;
  adapter?: unknown;
  template?: string;
  template_source?: string;
  template_action_code?: string;
  parser_selection?: string;
  parse_status: string;
  commands: string[];
  count: number;
  error_code?: string;
  raw_output?: string;
}

export interface DeviceExecutionPhase { success: boolean; output?: string;}

export interface DeviceExecutionState { hostname: string; status: string; phases: Record<string, DeviceExecutionPhase>; error?: string;}

export interface AutomationExecuteTabProps {
  t: (key: string) => string;
  language: string;
  sectionHeaderRowClass: string;
  devices: Device[];
  /** Device records retained for the IDs selected across server-paginated pages. */
  rememberedBatchDevices: Device[];
  selectedDevice: Device | null;
  batchMode: boolean;
  batchDeviceIds: string[];
  automationSearch: string;
  scenarioSearch: string;
  changeTicket?: string;
  setChangeTicket?: (val: string) => void;
  savedQueries: any[];
  filteredScenarios: AutomationScenario[];
  quickPlaybookScenario: AutomationScenario | null;
  quickPlaybookVars: Record<string, string>;
  quickPlaybookPlatform: string;
  quickPlaybookDryRun: boolean;
  quickPlaybookConcurrency: number;
  quickPlaybookPreview: QuickPlaybookPreview | null;
  quickRiskConfirmed: boolean;
  hasQuickTargets: boolean;
  quickMissingRequiredFields: string[];
  quickHasMixedPlatforms: boolean;
  quickPlatformMismatch: boolean;
  isQuickPlaybookRunning: boolean;
  quickExecutionResult: any;
  executionStatus: string;
  wsCompleteMsg: any;
  deviceStatusMap: Record<string, DeviceExecutionState>;
  quickQueryRunning: boolean;
  quickQueryOutput: string;
  quickQueryLabel: string;
  quickQueryStructured: any;
  quickQueryView: 'terminal' | 'table';
  quickQueryMaximized: boolean;
  quickQueryCommands: string[];
  quickQueryTable: QuickQueryTable;
  onNavigate: (path: string) => void;
  onAutomationSearchChange: (value: string) => void;
  onScenarioSearchChange: (value: string) => void;
  onToggleBatchMode: () => void;
  onToggleBatchDevice: (deviceId: string) => void;
  /** Persist a selected page record so execution still has its metadata after paging/navigation. */
  onRememberDevice: (device: Device) => void;
  onSelectDevice: (device: Device) => void;
  handleClearSelection: () => void;
  onOpenCustomCommandModal: () => void;
  onOpenScenario: (scenario: AutomationScenario) => void;
  onClearScenario: () => void;
  onQuickPlaybookVarChange: (key: string, value: string) => void;
  onQuickPlaybookConcurrencyChange: (value: number) => void;
  onQuickRiskConfirmedChange: (value: boolean) => void;
  onRunValidation: (changeTicket?: string) => void;
  onRunApply: (changeTicket?: string) => void;
  onRunQuickQuery: (label: string, commands: string, operationalCategory?: string, authRole?: string, options?: QuickQueryRunOptions) => void;
  onResetQuickQuery: () => void;
  onQuickQueryViewChange: (view: 'terminal' | 'table') => void;
  onQuickQueryMaximizedChange: (value: boolean) => void;
  onOpenCommandPreview: () => void;
  onExportQuickQueryTable: (commands: string[]) => void;
  copyTextWithFallback: (text: string) => Promise<boolean>;
  showToast: (message: string, tone: 'success' | 'error' | 'warning' | 'info') => void;
  onResetExecutionState: () => void;
  getPlatformLabel: (platform: string) => string;
}

