import { DataTable } from '../../../components/DataTable';
import React from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { AlertTriangle, ArrowRight, X } from 'lucide-react';
import { useEscapeClose } from '../../../hooks/useEscapeClose';
import { useFocusTrap } from '../../../hooks/useFocusTrap';
import { useIsMobile } from '../../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../../../components/ui/MobileCardList';

export interface MissingRackInfo { datacenter: string; rack: string; rowCount: number;}

export type ResolutionAction = 'unplaced' | 'skip' | 'map';

export interface RackResolution { action: ResolutionAction; targetRack?: string;}

interface AssetImportValidationModalProps {
  isOpen: boolean;
  onClose: () => void;
  language: string;
  missingRacks: MissingRackInfo[];
  existingRacks: any[];
  onConfirm: (resolutions: Record<string, RackResolution>) => void;
  saving: boolean;
}

export const AssetImportValidationModal: React.FC<AssetImportValidationModalProps> = ({isOpen, onClose, language, missingRacks, existingRacks, onConfirm, saving,}) => {
  const dialogRef = React.useRef<HTMLDivElement>(null);
  const dialogTitleId = React.useId();
  useEscapeClose(isOpen, onClose);
  useFocusTrap(dialogRef, isOpen, 'select');
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  // Key format: "datacenter|rack"
  const [resolutions, setResolutions] = React.useState<Record<string, RackResolution>>({});
  React.useEffect(() => {
    if (isOpen) {
      const initial: Record<string, RackResolution> = {};
      missingRacks.forEach(mr => {
        const key = `${mr.datacenter}|${mr.rack}`;
        initial[key] = { action: 'skip' };
      });
      setResolutions(initial);
    }
  }, [isOpen, missingRacks]);
  if (!isOpen) return null;
  const handleActionChange = (key: string, action: ResolutionAction) => {
    setResolutions(prev => ({
      ...prev,
      [key]: {
        ...prev[key],
        action,
        // Default targetRack to first match or empty if mapping
        targetRack: action === 'map' ? (prev[key].targetRack || '') : undefined
      }
    }));
  };
  const handleTargetChange = (key: string, val: string) => { setResolutions(prev => ({ ...prev, [key]: { ...prev[key], targetRack: val } })); };
  const handleSubmit = () => { onConfirm(resolutions); };
  return (
    <AnimatePresence>
      <motion.div
        className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-2 backdrop-blur-sm sm:p-4"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        onClick={onClose}
      >
        <motion.div
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby={dialogTitleId}
          className="nx-form-dialog-surface flex h-[90dvh] max-h-[92dvh] w-full max-w-[680px] flex-col overflow-hidden rounded-xl border sm:h-[80vh]"
          onClick={e => e.stopPropagation()}
          initial={{ scale: 0.98, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          exit={{ scale: 0.98, opacity: 0 }}
        >
          {/* Header */}
          <div className="nx-dialog-header shrink-0 flex items-center justify-between border-b px-4 py-3 sm:px-5 sm:py-4">
            <div className="flex min-w-0 items-center gap-2">
              <AlertTriangle className="shrink-0 text-[var(--ui-warning)]" size={18} />
              <h3 id={dialogTitleId} className="truncate text-sm font-bold text-[var(--ui-warning)]"> {zh ? '导入数据校验：发现未注册机柜' : 'Import Verification: Missing Racks Found'} </h3>
            </div>
            <button type="button" onClick={onClose} aria-label={zh ? '关闭' : 'Close'} className="flex min-h-10 min-w-10 shrink-0 items-center justify-center rounded-md p-1 text-black/40 hover:bg-black/5 sm:min-h-0 sm:min-w-0"> <X size={16} /> </button>
          </div>
          {/* Body */}
          <div className="flex-1 overflow-y-auto px-3.5 py-3 space-y-4 sm:px-6 sm:py-4">
            <p className="text-xs leading-relaxed text-black/60">
              {zh
                ? '以下机柜在指定站点中找不到。可先到机房管理导入机柜，再重试，或选择如何处理这些资产。'
                : 'These racks were not found at the specified sites. Import them in Rooms and try again, or choose how to import the affected assets.'}
            </p>
            {isMobile ? (
              <MobileCardList>
                {missingRacks.map(mr => {
                  const key = `${mr.datacenter}|${mr.rack}`;
                  const current = resolutions[key] || { action: 'skip' };
                  const site = mr.datacenter.trim().toLowerCase();
                  const dcRacks = existingRacks.filter(rack => [rack.site_id, rack.site_code, rack.site_name, rack.datacenter]
                    .some(value => value && String(value).trim().toLowerCase() === site));
                  return (
                    <MobileCard
                      key={key}
                      title={<span className="font-semibold text-black/80">{mr.rack}</span>}
                      subtitle={<span className="font-mono">{mr.datacenter || '-'}</span>}
                      badge={<span className="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-700">{mr.rowCount} {zh ? '台' : 'dev'}</span>}
                    >
                      <MobileCardField label={zh ? '影响行数' : 'Rows Affected'} value={`${mr.rowCount} ${zh ? '台设备' : 'devices'}`} />
                      <div className="space-y-2 pt-1">
                        <select
                          value={current.action}
                          title={zh ? '处理方式' : 'Action'}
                          aria-label={zh ? `${mr.rack} 的处理方式` : `Resolution for ${mr.rack}`}
                          onChange={e => handleActionChange(key, e.target.value as ResolutionAction)}
                          className="min-h-10 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-xs text-black/75 outline-none focus:border-[#00bceb]/40"
                        >
                          <option value="unplaced">{zh ? '导入为未上架资产' : 'Import Without Placement'}</option>
                          <option value="map" disabled={dcRacks.length === 0}> {zh ? (dcRacks.length > 0 ? '映射替换为已有机柜' : '映射替换 (当前DC无可用机柜)') : 'Map to Existing Rack'} </option>
                          <option value="skip">{zh ? '跳过导入这些设备' : 'Skip These Devices'}</option>
                        </select>
                        {current.action === 'map' && dcRacks.length > 0 && (
                          <select
                            value={current.targetRack || ''}
                            title={zh ? '映射的机柜' : 'Target Rack'}
                            aria-label={zh ? `${mr.rack} 映射到的机柜` : `Target rack for ${mr.rack}`}
                            onChange={e => handleTargetChange(key, e.target.value)}
                            className="min-h-10 w-full rounded-lg border border-amber-400 bg-white px-2.5 py-1.5 text-xs text-amber-800 outline-none"
                          >
                            <option value="">{zh ? '请选择目标机柜...' : 'Select target rack...'}</option>
                            {dcRacks.map(r => ( <option key={r.id} value={r.id}>{r.name} ({r.total_u}U)</option> ))}
                          </select>
                        )}
                      </div>
                    </MobileCard>
                  );
                })}
              </MobileCardList>
            ) : (
            <div className="overflow-x-auto border border-black/8 rounded-xl bg-black/[0.01]">
              <DataTable unstyled exportConfig={{ filename: 'asset-import-validation' }} className="nx-data-table nx-data-table--compact text-xs text-left">
                <thead>
                  <tr className="bg-black/[0.03] border-b border-black/8 font-bold text-black/50">
                    <th className="px-4 py-2.5">{zh ? '站点' : 'Site'}</th>
                    <th className="px-4 py-2.5">{zh ? '缺失机柜名称' : 'Missing Rack'}</th>
                    <th className="px-4 py-2.5 text-center">{zh ? '影响行数' : 'Rows Affected'}</th>
                    <th className="px-4 py-2.5 w-[280px]">{zh ? '处理策略' : 'Resolution Action'}</th>
                  </tr>
                </thead>
                <tbody>
                  {missingRacks.map(mr => {
                    const key = `${mr.datacenter}|${mr.rack}`;
                    const current = resolutions[key] || { action: 'skip' };
                    const site = mr.datacenter.trim().toLowerCase();
                    const dcRacks = existingRacks.filter(rack => [rack.site_id, rack.site_code, rack.site_name, rack.datacenter]
                      .some(value => value && String(value).trim().toLowerCase() === site));
                    return (
                      <tr key={key} className="border-b border-black/5 hover:bg-black/[0.01]">
                        <td className="px-4 py-3 font-mono font-medium">{mr.datacenter || '-'}</td>
                        <td className="px-4 py-3 font-semibold text-black/75">{mr.rack}</td>
                        <td className="px-4 py-3 text-center text-black/45">{mr.rowCount} {zh ? '台设备' : 'devices'}</td>
                        <td className="px-4 py-3 space-y-2">
                          <select
                            value={current.action}
                            title={zh ? '处理方式' : 'Action'}
                            aria-label={zh ? `${mr.rack} 的处理方式` : `Resolution for ${mr.rack}`}
                            onChange={e => handleActionChange(key, e.target.value as ResolutionAction)}
                            className="w-full bg-white border border-black/8 rounded-lg px-2 py-1 text-xs text-black/65 outline-none focus:border-[#00bceb]/25"
                          >
                            <option value="unplaced">{zh ? '导入为未上架资产' : 'Import Without Placement'}</option>
                            <option value="map" disabled={dcRacks.length === 0}> {zh ? (dcRacks.length > 0 ? '映射替换为已有机柜' : '映射替换 (当前DC无可用机柜)') : 'Map to Existing Rack'} </option>
                            <option value="skip">{zh ? '跳过导入这些设备' : 'Skip These Devices'}</option>
                          </select>
                          {current.action === 'map' && dcRacks.length > 0 && (
                            <select
                              value={current.targetRack || ''}
                              title={zh ? '映射的机柜' : 'Target Rack'}
                              aria-label={zh ? `${mr.rack} 映射到的机柜` : `Target rack for ${mr.rack}`}
                              onChange={e => handleTargetChange(key, e.target.value)}
                              className="w-full bg-white border border-amber-400 rounded-lg px-2 py-1 text-xs text-amber-800 outline-none"
                            >
                              <option value="">{zh ? '请选择目标机柜...' : 'Select target rack...'}</option>
                              {dcRacks.map(r => ( <option key={r.id} value={r.id}>{r.name} ({r.total_u}U)</option> ))}
                            </select>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </DataTable>
            </div>
            )}
          </div>
          {/* Footer */}
          <div className="nx-form-dialog-footer shrink-0 flex flex-wrap justify-end gap-2 px-4 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:px-5 sm:py-3">
            <button type="button" onClick={onClose} className="nx-dialog-action-secondary min-h-10 rounded-lg border px-3 py-1.5 text-xs sm:min-h-0" > {zh ? '取消' : 'Cancel'} </button>
            <button
              type="button"
              onClick={handleSubmit}
              disabled={saving || Object.values(resolutions).some(r => r.action === 'map' && !r.targetRack)}
              className="nx-dialog-action-primary inline-flex min-h-10 items-center gap-1 rounded-lg border px-4 py-1.5 text-xs font-bold disabled:opacity-50 sm:min-h-0"
            >
              {saving ? (zh ? '导入中...' : 'Importing...') : (zh ? '确认并继续导入' : 'Confirm & Proceed')}
              <ArrowRight size={13} />
            </button>
          </div>
        </motion.div>
      </motion.div>
    </AnimatePresence>
  );
};

