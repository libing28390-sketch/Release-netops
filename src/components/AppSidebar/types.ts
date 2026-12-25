/**
 * Type definitions for AppSidebar navigation components.
 */

/** A navigable child item within a NavGroup */
export interface NavChild {
  /** Unique identifier */
  id: string;
  /** Chinese label */
  label: string;
  /** English label */
  labelEn?: string;
  /** lucide-react icon key (only used in section-type groups) */
  icon?: string;
  /** Route path */
  path: string;
  /** Optional sub-group heading rendered above this item inside a long group (e.g. AI 中心 → 基础设施) */
  groupLabel?: string;
  /** English sub-group heading */
  groupLabelEn?: string;
  /** Badge key to look up in alertCounts */
  badge?: 'monitoring' | 'alerts';
  /** Whether badge should use critical (red) styling */
  badgeCritical?: boolean;
  /** Prefix for active route matching (e.g. '/config/' matches /config/backup, /config/diff) */
  activeMatch?: string;
  /** If set, only users with this role (or higher) can see this item */
  requiredRole?: string;
  /** If set, the navigation item requires this AI permission. */
  requiredPermission?: string;
  /** Optional nested navigation items rendered below this item */
  children?: NavChild[];
}

/** A top-level navigation group / section */
export interface NavGroup {
  /** Unique identifier */
  id: string;
  /** Chinese section label */
  label: string;
  /** English section label */
  labelEn?: string;
  /** lucide-react icon key for the section header */
  icon?: string;
  /** Badge key shown on section header */
  badge?: 'monitoring' | 'alerts';
  /** Whether section badge uses critical styling */
  badgeCritical?: boolean;
  /** If true, renders as flat section (children have individual icons) */
  section?: boolean;
  /** Child navigation items */
  children: NavChild[];
}
