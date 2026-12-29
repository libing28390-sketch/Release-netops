import React from 'react';
import { motion } from 'motion/react';
import { X, type LucideIcon } from 'lucide-react';
import { useEscapeClose } from '../hooks/useEscapeClose';

interface ResultStatusModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  closeTitle: string;
  icon: LucideIcon;
  iconClassName?: string;
  headerClassName?: string;
  panelClassName?: string;
  bodyClassName?: string;
  closeDisabled?: boolean;
  onBackdropClick?: () => void;
  children: React.ReactNode;
}

const ResultStatusModal: React.FC<ResultStatusModalProps> = ({
  open,
  onClose,
  title,
  closeTitle,
  icon: Icon,
  iconClassName = 'bg-slate-900 text-white',
  headerClassName = 'border-b border-black/5 bg-black/[0.01]',
  panelClassName = 'w-full max-w-md max-h-[92dvh] flex flex-col rounded-2xl shadow-2xl border border-black/5 overflow-hidden bg-white',
  bodyClassName = 'p-5 space-y-4',
  closeDisabled = false,
  onBackdropClick,
  children,
}) => {
  useEscapeClose(open, onClose);
  if (!open) return null;
  const handleBackdropClick = () => { if (closeDisabled) return; (onBackdropClick || onClose)(); };
  return (
    <div className="fixed inset-0 bg-black/40 backdrop-blur-sm z-[60] flex items-center justify-center p-2 sm:p-4" role="dialog" aria-modal="true" onClick={handleBackdropClick}>
      <motion.div initial={{ scale: 0.94, opacity: 0, y: 14 }} animate={{ scale: 1, opacity: 1, y: 0 }} className={panelClassName} onClick={(event) => event.stopPropagation()} >
        <div className={`p-4 sm:p-5 flex shrink-0 items-center justify-between gap-2 ${headerClassName}`}>
          <div className="flex items-center gap-3 min-w-0">
            <div className={`w-10 h-10 shrink-0 rounded-xl flex items-center justify-center ${iconClassName}`}>
              <Icon size={18} />
            </div>
            <h3 className="text-sm font-semibold truncate">{title}</h3>
          </div>
          {!closeDisabled && (
            <button onClick={onClose} title={closeTitle} className="shrink-0 text-black/30 hover:text-black"> <X size={18} /> </button>
          )}
        </div>
        <div className={`min-h-0 flex-1 overflow-y-auto ${bodyClassName}`}>{children}</div>
      </motion.div>
    </div>
  );
};

export default ResultStatusModal;

