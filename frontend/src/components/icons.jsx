// Small stroke icons (24x24 grid), drawn inline so they take the text colour.

const Svg = ({ size = 20, strokeWidth = 2, children, ...rest }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
    {...rest}
  >
    {children}
  </svg>
);

export const OrchestratorIcon = (p) => (
  <Svg {...p}>
    <circle cx="12" cy="4.5" r="2.3" />
    <circle cx="4.5" cy="19.5" r="2.3" />
    <circle cx="12" cy="19.5" r="2.3" />
    <circle cx="19.5" cy="19.5" r="2.3" />
    <path d="M12 6.8V17.2M4.5 17.2V14.5a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v2.7" />
  </Svg>
);

export const SqlIcon = (p) => (
  <Svg {...p}>
    <ellipse cx="9" cy="5" rx="6" ry="2.5" />
    <path d="M3 5v12c0 1.4 2.7 2.5 6 2.5M15 5v4.5M3 11c0 1.4 2.7 2.5 6 2.5" />
    <path d="M14 21v-4M17.5 21v-7.5M21 21v-10" />
  </Svg>
);

export const ReviewIcon = (p) => (
  <Svg {...p}>
    <path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z" />
    <path d="M9 12l2 2 4-4" />
  </Svg>
);

export const InsightIcon = (p) => (
  <Svg {...p}>
    <path d="M9 18h6M10 21h4" />
    <path d="M12 3a6 6 0 0 0-3.6 10.8c.7.5 1.1 1.3 1.1 2.1V16h5v-.1c0-.8.4-1.6 1.1-2.1A6 6 0 0 0 12 3z" />
  </Svg>
);

export const AgentIcon = (p) => (
  <Svg {...p}>
    <rect x="4" y="7" width="16" height="12" rx="3" />
    <path d="M12 3v4M9 12h.01M15 12h.01" />
  </Svg>
);

export const LogoIcon = (p) => (
  <Svg {...p}>
    <circle cx="5" cy="12" r="2.5" />
    <circle cx="19" cy="5" r="2.5" />
    <circle cx="19" cy="19" r="2.5" />
    <path d="M7.5 12h4l5-6M11.5 12l5 6" />
  </Svg>
);

export const SparkIcon = (p) => (
  <Svg {...p}>
    <path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z" />
  </Svg>
);

export const DatabaseIcon = (p) => (
  <Svg {...p}>
    <ellipse cx="12" cy="5.5" rx="7" ry="2.5" />
    <path d="M5 5.5v13c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-13" />
  </Svg>
);

export const PlusIcon = (p) => (
  <Svg {...p}>
    <path d="M12 5v14M5 12h14" />
  </Svg>
);
export const CloseIcon = (p) => (
  <Svg {...p}>
    <path d="M6 6l12 12M18 6L6 18" />
  </Svg>
);
export const TrashIcon = (p) => (
  <Svg {...p}>
    <path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />
  </Svg>
);
export const MenuIcon = (p) => (
  <Svg {...p}>
    <path d="M4 7h16M4 12h16M4 17h16" />
  </Svg>
);
export const SendIcon = (p) => (
  <Svg {...p}>
    <path d="M12 19V5M6 11l6-6 6 6" />
  </Svg>
);
export const SunIcon = (p) => (
  <Svg {...p}>
    <circle cx="12" cy="12" r="4" />
    <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
  </Svg>
);
export const MoonIcon = (p) => (
  <Svg {...p}>
    <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />
  </Svg>
);
export const PanelIcon = (p) => (
  <Svg {...p}>
    <rect x="3" y="4" width="18" height="16" rx="2" />
    <path d="M15 4v16" />
  </Svg>
);
export const ChartIcon = (p) => (
  <Svg {...p}>
    <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
  </Svg>
);
export const DownloadIcon = (p) => (
  <Svg {...p}>
    <path d="M12 3v12M7 10l5 5 5-5M5 21h14" />
  </Svg>
);
export const RunAgainIcon = (p) => (
  <Svg {...p}>
    <path d="M3 12a9 9 0 1 0 2.6-6.4L3 8M3 3v5h5" />
  </Svg>
);
export const RefreshIcon = (p) => (
  <Svg {...p}>
    <path d="M20 11a8 8 0 0 0-14.3-4L3.5 9M3.5 4v5h5M4 13a8 8 0 0 0 14.3 4l2.2-2M20.5 20v-5h-5" />
  </Svg>
);

export const StopIcon = (p) => (
  <Svg {...p}>
    <rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" />
  </Svg>
);
export const CopyIcon = (p) => (
  <Svg {...p}>
    <path d="M9 9h11v11H9zM5 15H4V4h11v1" />
  </Svg>
);
export const CheckIcon = (p) => (
  <Svg {...p}>
    <path d="M5 12l5 5L20 7" />
  </Svg>
);
export const FlaskIcon = (p) => (
  <Svg {...p}>
    <path d="M9 3h6M10 3v6L5 19a1.5 1.5 0 0 0 1.3 2h11.4a1.5 1.5 0 0 0 1.3-2L14 9V3" />
  </Svg>
);
export const AlertIcon = (p) => (
  <Svg {...p}>
    <path d="M12 3l9.5 17h-19z" />
    <path d="M12 10v4M12 17.5h.01" />
  </Svg>
);
export const SheetIcon = (p) => (
  <Svg {...p}>
    <rect x="4" y="3" width="16" height="18" rx="2" />
    <path d="M4 9h16M4 15h16M10 3v18" />
  </Svg>
);
export const FileIcon = (p) => (
  <Svg {...p}>
    <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" />
    <path d="M14 3v6h6M8 14h8M8 17h5" />
  </Svg>
);

export const UploadIcon = (p) => (
  <Svg {...p}>
    <path d="M12 15V4M7.5 8.5L12 4l4.5 4.5" />
    <path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
  </Svg>
);
export const LockIcon = (p) => (
  <Svg {...p}>
    <rect x="5" y="11" width="14" height="10" rx="2" />
    <path d="M8 11V7.5a4 4 0 0 1 8 0V11" />
  </Svg>
);
/** The Excel Agent: a sheet with a spark. */
export const ExcelIcon = (p) => (
  <Svg {...p}>
    <rect x="3.5" y="3" width="13" height="18" rx="2" />
    <path d="M3.5 9h13M3.5 15h13M9 3v18" />
    <path d="M20 4.5v4M18 6.5h4" />
  </Svg>
);

export const QualityIcon = (p) => (
  <Svg {...p}>
    <circle cx="10.5" cy="10.5" r="6.5" />
    <path d="M15.5 15.5L21 21M7.8 10.6l1.9 1.9 3.4-3.6" />
  </Svg>
);

/** Icon of a workflow node, by node id. New agents fall back to a generic icon. */
export const NODE_ICONS = {
  excel: ExcelIcon,
  orchestrator: OrchestratorIcon,
  sql_analysis: SqlIcon,
  plan_review: ReviewIcon,
  sql_review: ReviewIcon,
  data_quality: QualityIcon,
  insight: InsightIcon,
};
export const nodeIcon = (id) => NODE_ICONS[id] ?? AgentIcon;

/** The analyst: a small round robot (the chat button). */
export const RobotIcon = (p) => (
  <Svg {...p}>
    <path d="M12 2.5v2.5" />
    <circle cx="12" cy="2.3" r="0.6" fill="currentColor" />
    <rect x="4.5" y="5" width="15" height="12" rx="6" />
    <circle cx="9.3" cy="10.6" r="1.3" fill="currentColor" stroke="none" />
    <circle cx="14.7" cy="10.6" r="1.3" fill="currentColor" stroke="none" />
    <path d="M10 14.1c1.2.8 2.8.8 4 0M2.5 10v2.5M21.5 10v2.5M8.5 17l-1 3.5M15.5 17l1 3.5" />
  </Svg>
);
export const EditIcon = (p) => (
  <Svg {...p}>
    <path d="M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4" />
  </Svg>
);
export const UndoIcon = (p) => (
  <Svg {...p}>
    <path d="M9 14L4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3" />
  </Svg>
);
export const ArrowUpIcon = (p) => (
  <Svg {...p}>
    <path d="M12 19V5M6 11l6-6 6 6" />
  </Svg>
);
export const FilterIcon = (p) => (
  <Svg {...p}>
    <path d="M4 5h16l-6.2 7.4V19l-3.6-2v-4.6z" />
  </Svg>
);
export const ChevronIcon = (p) => (
  <Svg {...p}>
    <path d="M9 5l7 7-7 7" />
  </Svg>
);
export const ArrowDownIcon = (p) => (
  <Svg {...p}>
    <path d="M12 5v14M6 13l6 6 6-6" />
  </Svg>
);
