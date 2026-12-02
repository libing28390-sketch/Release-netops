import React from 'react';

export interface AssetChassisMember {
  entity_index: number;
  serial_number: string;
  entity_name: string;
  entity_description: string;
  model: string;
  collected_at: string;
}

export function normalizeAssetChassisMembers(value: unknown): AssetChassisMember[] {
  if (!Array.isArray(value)) return [];

  return value.flatMap((entry): AssetChassisMember[] => {
    if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) return [];
    const row = entry as Record<string, unknown>;
    const entityIndex = row['entity_index'];
    const serialNumber = row['serial_number'];
    const entityName = row['entity_name'];
    const entityDescription = row['entity_description'];
    const model = row['model'];
    const collectedAt = row['collected_at'];

    if (typeof entityIndex !== 'number' || !Number.isSafeInteger(entityIndex) || entityIndex < 1) return [];
    if (
      typeof serialNumber !== 'string'
      || typeof entityName !== 'string'
      || typeof entityDescription !== 'string'
      || typeof model !== 'string'
      || typeof collectedAt !== 'string'
    ) return [];

    return [{
      entity_index: entityIndex,
      serial_number: serialNumber,
      entity_name: entityName,
      entity_description: entityDescription,
      model,
      collected_at: collectedAt,
    }];
  });
}

export interface AssetStackMember {
  id: string;
  asset_id: string;
  member_number: number;
  role: string;
  serial_number: string;
  observed_serial_number?: string;
  physical_asset_tag: string;
  model: string;
  u_height: number | null;
  status: string;
  presence_status: string;
  identity_status: string;
  reconciliation_status?: string;
  is_placed: boolean;
  placement_id: string | null;
  rack_id: string | null;
  rack_name: string | null;
  start_u: number | null;
  position: string | null;
}

export function normalizeAssetStackMembers(value: unknown): AssetStackMember[] {
  if (!Array.isArray(value)) return [];

  return value.flatMap((entry): AssetStackMember[] => {
    if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) return [];
    const row = entry as Record<string, unknown>;
    const id = typeof row['id'] === 'string' ? row['id'].trim() : '';
    const rawNum = row['member_number'];
    const memberNumber = typeof rawNum === 'number'
      ? rawNum
      : typeof rawNum === 'string' && rawNum.trim() !== ''
        ? parseInt(rawNum, 10)
        : Number.NaN;
    if (!id || !Number.isSafeInteger(memberNumber) || memberNumber < 1) return [];

    const s = (k: string, d = '') => (row[k] != null ? String(row[k]).trim() : d);
    const nOrNull = (k: string): number | null => {
      const v = row[k];
      if (v == null || v === '') return null;
      const parsed = typeof v === 'number' ? v : parseInt(String(v), 10);
      return Number.isFinite(parsed) ? parsed : null;
    };

    const placementId = s('placement_id') || null;
    const rackId = s('rack_id') || null;
    const rackName = s('rack_name') || null;
    const startU = nOrNull('start_u') ?? nOrNull('u_start');
    const isPlaced = typeof row['is_placed'] === 'boolean'
      ? row['is_placed']
      : Boolean(placementId || rackId);

    return [{
      id,
      asset_id: s('asset_id'),
      member_number: memberNumber,
      role: s('role', 'unknown'),
      serial_number: s('serial_number'),
      observed_serial_number: s('observed_serial_number') || undefined,
      physical_asset_tag: s('physical_asset_tag'),
      model: s('model'),
      u_height: nOrNull('u_height'),
      status: s('status', 'active'),
      presence_status: s('presence_status', 'unknown'),
      identity_status: s('identity_status', 'confirmed'),
      reconciliation_status: s('reconciliation_status') || undefined,
      is_placed: isPlaced,
      placement_id: placementId,
      rack_id: rackId,
      rack_name: rackName,
      start_u: startU,
      position: s('position') || null,
    }];
  });
}

function formatStackRole(role: string): string {
  const norm = (role || '').trim().toLowerCase();
  if (norm === 'master') return 'Master';
  if (norm === 'standby') return 'Standby';
  if (norm === 'member') return 'Member';
  if (norm && norm !== 'unknown') return norm.charAt(0).toUpperCase() + norm.slice(1);
  return '';
}

export function AssetStackMembers({
  members,
  zh,
  onJumpToRack,
}: {
  members?: AssetStackMember[];
  zh: boolean;
  onJumpToRack?: (rackId: string, placementId?: string | null) => void;
}) {
  if (!members?.length) return null;

  const placedCount = members.filter(m => m.is_placed || Boolean(m.placement_id || m.rack_id)).length;
  const title = zh ? '堆叠物理成员' : 'Stack physical members';

  return (
    <section
      aria-label={title}
      className="col-span-full min-w-0 rounded-lg border border-indigo-500/25 bg-indigo-500/[0.04] p-3"
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-xs font-semibold text-[var(--ui-fg)]">{title}</h4>
        <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-[10px] font-medium text-indigo-700 dark:text-indigo-300">
          {zh ? `${placedCount}/${members.length} 已上架` : `${placedCount}/${members.length} mounted`}
        </span>
      </div>
      <div className="grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2">
        {members.map(member => {
          const roleLabel = formatStackRole(member.role);
          const badge = roleLabel ? `M${member.member_number} · ${roleLabel}` : `M${member.member_number}`;
          const presenceNorm = (member.presence_status || 'unknown').toLowerCase();
          const presenceText =
            presenceNorm === 'online'
              ? (zh ? '在线' : 'Online')
              : presenceNorm === 'offline'
                ? (zh ? '离线' : 'Offline')
                : (zh ? '未知' : 'Unknown');
          const presenceCls =
            presenceNorm === 'online'
              ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
              : presenceNorm === 'offline'
                ? 'bg-rose-500/15 text-rose-700 dark:text-rose-300'
                : 'bg-slate-500/15 text-slate-600 dark:text-slate-300';
          const identityNorm = (member.identity_status || member.reconciliation_status || 'confirmed').toLowerCase();
          const showIdentityWarn = identityNorm === 'sn_conflict' || identityNorm === 'pending_verification';
          const identityText =
            identityNorm === 'sn_conflict'
              ? (zh ? 'SN 冲突' : 'SN conflict')
              : (zh ? '身份待核验' : 'Pending verification');
          const isPlaced = member.is_placed || Boolean(member.placement_id || member.rack_id);
          const locationText = isPlaced
            ? `${member.rack_name || member.rack_id || (zh ? '已上架' : 'Mounted')}${member.start_u != null ? ` / U${member.start_u}` : ''}`
            : (zh ? '待上架' : 'Unplaced');

          return (
            <article
              key={member.id}
              className="min-w-0 rounded-md border border-[var(--ui-border)] bg-[var(--ui-surface)] p-2.5"
            >
              <div className="flex min-w-0 flex-wrap items-center justify-between gap-1.5">
                <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[11px] font-bold text-indigo-700 dark:text-indigo-300">
                  {badge}
                </span>
                <div className="flex items-center gap-1">
                  <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${presenceCls}`}>
                    {presenceText}
                  </span>
                  {showIdentityWarn && (
                    <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-300">
                      {identityText}
                    </span>
                  )}
                </div>
              </div>
              <dl className="mt-2 space-y-1 text-[11px] leading-relaxed">
                <div className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-2">
                  <dt className="text-[var(--ui-fg-muted)]">{zh ? '物理 SN' : 'Serial No.'}</dt>
                  <dd className="min-w-0 break-all font-mono text-[var(--ui-fg)]">{member.serial_number || '—'}</dd>
                </div>
                {(member.model || member.u_height != null) && (
                  <div className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-2">
                    <dt className="text-[var(--ui-fg-muted)]">{zh ? '型号 / 高度' : 'Model / U'}</dt>
                    <dd className="min-w-0 break-words text-[var(--ui-fg)]">
                      {[member.model, member.u_height != null ? `${member.u_height}U` : ''].filter(Boolean).join(' · ') || '—'}
                    </dd>
                  </div>
                )}
                <div className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] items-center gap-x-2">
                  <dt className="text-[var(--ui-fg-muted)]">{zh ? '机柜位置' : 'Rack slot'}</dt>
                  <dd className="flex min-w-0 items-center justify-between gap-1.5">
                    <span className={`truncate font-mono ${isPlaced ? 'font-semibold text-cyan-700 dark:text-cyan-300' : 'text-[var(--ui-fg-muted)]'}`}>
                      {locationText}
                    </span>
                    {isPlaced && member.rack_id && onJumpToRack && (
                      <button
                        type="button"
                        onClick={() => onJumpToRack(member.rack_id!, member.placement_id)}
                        className="shrink-0 rounded border border-cyan-500/40 bg-cyan-500/10 px-1.5 py-0.5 text-[10px] font-medium text-cyan-700 hover:bg-cyan-500/20 dark:text-cyan-300"
                      >
                        {zh ? '跳转机柜' : 'Jump'}
                      </button>
                    )}
                  </dd>
                </div>
              </dl>
            </article>
          );
        })}
      </div>
    </section>
  );
}

export function AssetChassisMembers({ members, zh }: { members?: AssetChassisMember[]; zh: boolean }) {
  if (!members?.length) return null;

  const title = members.length > 1
    ? (zh ? '堆叠/机箱序列号' : 'Stacking / chassis serial numbers')
    : (zh ? '机箱序列号' : 'Chassis serial number');

  return (
    <section
      aria-label={title}
      className="col-span-full min-w-0 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-3"
    >
      <h4 className="mb-2 text-xs font-semibold text-[var(--ui-fg)]">{title}</h4>
      <div className="grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2">
        {members.map(member => {
          const entityName = member.entity_name.trim();
          const fallbackName = zh
            ? '实体 ' + member.entity_index + ' · 成员归属待确认'
            : 'Entity ' + member.entity_index + ' · membership unconfirmed';
          const description = member.entity_description.trim();
          const model = member.model.trim();

          return (
            <article key={member.entity_index} className="min-w-0 rounded-md border border-[var(--ui-border)] bg-[var(--ui-surface)] p-2.5">
              <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-2 gap-y-1">
                <h5 className="min-w-0 break-words text-xs font-medium text-[var(--ui-fg)]">
                  {entityName || fallbackName}
                </h5>
                <span className="shrink-0 text-[10px] text-[var(--ui-fg-subtle)]">
                  {zh ? '实体索引 ' : 'Entity index '}{member.entity_index}
                </span>
              </div>
              <dl className="mt-2 space-y-1 text-[11px] leading-relaxed">
                <div className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-2">
                  <dt className="text-[var(--ui-fg-muted)]">{zh ? '序列号' : 'Serial number'}</dt>
                  <dd className="min-w-0 break-all font-mono text-[var(--ui-fg)]">{member.serial_number.trim() || '—'}</dd>
                </div>
                {model && (
                  <div className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-2">
                    <dt className="text-[var(--ui-fg-muted)]">{zh ? '型号' : 'Model'}</dt>
                    <dd className="min-w-0 break-words text-[var(--ui-fg)]">{model}</dd>
                  </div>
                )}
                {description && (
                  <div className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-2">
                    <dt className="text-[var(--ui-fg-muted)]">{zh ? '描述' : 'Description'}</dt>
                    <dd className="min-w-0 break-words text-[var(--ui-fg)]">{description}</dd>
                  </div>
                )}
              </dl>
            </article>
          );
        })}
      </div>
    </section>
  );
}
