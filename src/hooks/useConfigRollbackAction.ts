import { useCallback } from 'react';
import type { ConfigVersion, Device } from '../types';

interface UseConfigRollbackActionParams {
  selectedDevice: Device | null;
  setSelectedDevice: React.Dispatch<React.SetStateAction<Device | null>>;
  setDevices: React.Dispatch<React.SetStateAction<Device[]>>;
  setViewingConfig: React.Dispatch<React.SetStateAction<ConfigVersion | null>>;
  setShowConfigModal: React.Dispatch<React.SetStateAction<boolean>>;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

export const useConfigRollbackAction = ({
  selectedDevice: _selectedDevice,
  setSelectedDevice: _setSelectedDevice,
  setDevices: _setDevices,
  setViewingConfig: _setViewingConfig,
  setShowConfigModal: _setShowConfigModal,
  showToast,
}: UseConfigRollbackActionParams) => {
  const handleRollbackConfig = useCallback(async (device: Device, version: ConfigVersion) => {
    const target = device.hostname || device.id;
    showToast(
      `Direct un-ticketed rollback for ${target} (${version.id}) is disabled. Use Config Drift/Diff Rollback Preview (/api/config-drift/rollback-preview) and execute via an approved Change Order.`,
      'error',
    );
  }, [showToast]);
  return { handleRollbackConfig };
};

