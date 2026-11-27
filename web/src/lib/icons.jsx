// Small stroke icons shared across the app (24-unit grid, drawn in currentColor).
export const CloseIcon = () => (
  <svg className="x-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
);

// 16 px stroke icons (Tabler's shapes, MIT). `ico` sets the size and stroke; pass `className` for the rest.
const icon = (children) => ({ className = "" } = {}) => (
  <svg className={`ico ${className}`.trim()} viewBox="0 0 24 24" aria-hidden="true">{children}</svg>
);

export const SwapIcon = icon(<path d="M7 4v16M7 4L4 7M7 4l3 3M17 20V4M17 20l-3-3M17 20l3-3" />);
export const PinIcon = icon(<><path d="M12 21s-6-5.2-6-10a6 6 0 0112 0c0 4.8-6 10-6 10z" /><circle cx="12" cy="11" r="2" /></>);
export const LocateIcon = icon(<><circle cx="12" cy="12" r="3" /><circle cx="12" cy="12" r="7" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3" /></>);
export const ClockIcon = icon(<><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>);
export const ChevronIcon = icon(<path d="M6 9l6 6 6-6" />);
export const RefreshIcon = icon(<path d="M20 11a8 8 0 10-2.3 5.7M20 4v7h-7" />);
export const HomeIcon = icon(<path d="M4 11l8-7 8 7M6 10v10h12V10" />);
export const WorkIcon = icon(<><rect x="3" y="7" width="18" height="13" rx="2" /><path d="M9 7V5a2 2 0 012-2h2a2 2 0 012 2v2M3 13h18" /></>);
export const PlusIcon = icon(<path d="M12 5v14M5 12h14" />);
export const PlayIcon = icon(<path className="fill" d="M8 5.5v13l11-6.5z" />);
export const PauseIcon = icon(<><rect className="fill" x="6.5" y="5" width="4" height="14" rx="1" /><rect className="fill" x="13.5" y="5" width="4" height="14" rx="1" /></>);
