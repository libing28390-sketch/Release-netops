import React from 'react';
import { PlusCircle, X } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';

interface DialogProps { zh: boolean; title: string; message: string; onClose: () => void; onConfirm: () => void;}

interface EditorProps extends DialogProps { errorMsg: string; fadeOnly?: boolean; children: React.ReactElement | false;}

export function IpamRecordEditor({ zh, title, message, errorMsg, children, onClose, onConfirm, fadeOnly }: EditorProps) {
  return (
    <AnimatePresence>
      {children && (
        <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-50 p-4">
          <motion.div
            role="dialog"
            aria-modal="true"
            initial={fadeOnly ? { opacity: 0 } : { scale: 0.95, opacity: 0 }}
            animate={fadeOnly ? { opacity: 1 } : { scale: 1, opacity: 1 }}
            exit={fadeOnly ? { opacity: 0 } : { scale: 0.95, opacity: 0 }}
            className="bg-white w-full max-w-lg rounded-3xl overflow-hidden shadow-2xl border border-black/5 flex flex-col max-h-[92dvh]"
          >
            <div className="px-6 py-5 border-b border-gray-100 flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-2xl bg-cyan-50 flex items-center justify-center text-cyan-600"> <PlusCircle size={20} /> </div>
                <div> <h3 className="font-bold text-gray-900">{title}</h3> <p className="text-xs text-gray-500 mt-0.5">{message}</p> </div>
              </div>
              <button type="button" aria-label={zh ? '关闭' : 'Close'} onClick={onClose} className="p-1.5 rounded-lg hover:bg-gray-50 transition-colors text-gray-400"> <X size={16} /> </button>
            </div>
            <div className="flex-1 overflow-y-auto p-6 space-y-4">
              {errorMsg && (
                <div className="p-3.5 rounded-2xl bg-rose-50 border border-rose-200 text-xs font-semibold text-rose-600"> {errorMsg} </div>
              )}
              {children}
            </div>
            <div className="px-6 pt-4 pb-[calc(1rem+var(--safe-bottom))] bg-gray-50 border-t border-gray-100 flex items-center justify-end gap-3 flex-shrink-0">
              <button type="button" onClick={onClose} className="px-4 py-2 text-xs font-bold text-gray-500 hover:bg-gray-100 rounded-xl"> {zh ? '取消' : 'Cancel'} </button>
              <button type="button" onClick={onConfirm} className="px-6 py-2 bg-gradient-to-r from-cyan-500 to-blue-600 hover:from-cyan-600 hover:to-blue-700 text-white text-xs font-extrabold rounded-xl shadow-md transition-all active:scale-95">
                {zh ? '确认保存' : 'Save'}
              </button>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}

interface DeleteProps extends Omit<DialogProps, 'onConfirm'> { recordId: string | null; onConfirm: (id: string) => void;}

export function IpamDeleteConfirmation({ zh, title, message, onClose, onConfirm, recordId }: DeleteProps) {
  return (
    <AnimatePresence>
      {recordId && (
        <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-50 p-4">
          <motion.div
            role="dialog"
            aria-modal="true"
            initial={{ scale: 0.95, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            exit={{ scale: 0.95, opacity: 0 }}
            className="bg-white w-full max-w-md rounded-3xl overflow-hidden shadow-2xl border border-black/5"
          >
            <div className="p-6"> <h3 className="text-base font-bold text-gray-900 mb-2">{title}</h3> <p className="text-xs text-gray-500 leading-relaxed"> {message} </p> </div>
            <div className="px-6 py-4 bg-gray-50 flex items-center justify-end gap-3 border-t border-gray-100">
              <button type="button" onClick={onClose} className="px-3 py-1.5 text-xs text-gray-500 hover:bg-gray-100 rounded-lg"> {zh ? '取消' : 'Cancel'} </button>
              <button type="button" onClick={() => onConfirm(recordId)} className="px-4 py-1.5 text-xs bg-rose-500 hover:bg-rose-600 text-white rounded-lg font-bold">
                {zh ? '确定删除' : 'Delete'}
              </button>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}

interface FieldOptions { id?: string; type?: 'text' | 'date' | 'textarea'; half?: boolean; placeholder?: string;}

const fieldClass = 'w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 outline-none focus:border-cyan-400 focus:bg-white transition-all font-medium bg-gray-50/50';

type TextKey<T> = { [K in keyof T]: string extends T[K] ? K : never }[keyof T];

export function createIpamFieldRenderer<T extends Record<TextKey<T>, string>>(form: T, setForm: React.Dispatch<React.SetStateAction<T>>) {
  return (key: TextKey<T>, label: string, { id, type = 'text', half, placeholder }: FieldOptions) => {
    const binding = {
      value: form[key],
      onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
        setForm((prev) => ({ ...prev, [key]: event.target.value })),
      placeholder,
    };
    return (
      <div className={half ? 'space-y-1.5' : 'space-y-1.5 sm:col-span-2'}>
        <label htmlFor={id} className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{label}</label>
        {type === 'textarea' ? (
          <textarea id={id} {...binding} rows={2} className={fieldClass + ' resize-none'} />
        ) : (
          <input id={id} type={type} {...binding} className={fieldClass} />
        )}
      </div>
    );
  };
}

