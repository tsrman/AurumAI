"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Loader2, MoreVertical } from "lucide-react";
import { cn } from "@/lib/utils";

export interface ActionMenuItem {
  key: string;
  label: string;
  icon: ReactNode;
  danger?: boolean;
  onSelect: () => void;
}

export interface ActionMenuProps {
  triggerLabel: string;
  menuLabel: string;
  items: ActionMenuItem[];
  busy?: boolean;
  triggerClassName?: string;
  menuWidthPx?: number;
}

/** A three-dot menu. The fixed-position dropdown is portalled to the body and measures the
 * available space, so it opens upward near the bottom of the viewport. */
export function ActionMenu({
  triggerLabel,
  menuLabel,
  items,
  busy = false,
  triggerClassName,
  menuWidthPx = 192,
}: ActionMenuProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuPosition, setMenuPosition] = useState<{ top: number; left: number } | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);

  const positionMenu = useCallback(() => {
    const trigger = menuButtonRef.current;
    const menu = menuRef.current;
    if (!trigger) return;
    const triggerRect = trigger.getBoundingClientRect();
    const menuHeight = menu?.offsetHeight ?? 0;
    const gap = 6;
    const spaceBelow = window.innerHeight - triggerRect.bottom;
    const spaceAbove = triggerRect.top;
    const openUpward = spaceBelow < menuHeight + gap && spaceAbove > spaceBelow;
    const top = openUpward
      ? Math.max(gap, triggerRect.top - menuHeight - gap)
      : triggerRect.bottom + gap;
    const left = Math.min(
      Math.max(gap, triggerRect.right - menuWidthPx),
      window.innerWidth - menuWidthPx - gap
    );
    setMenuPosition({ top, left });
  }, [menuWidthPx]);

  // Runs before paint: first commit mounts the menu (off-screen if
  // menuPosition is still null), this recomputes its final position once
  // its real height is known.
  useLayoutEffect(() => {
    /* eslint-disable react-hooks/set-state-in-effect -- positioning needs the
       mounted menu's real height, which only exists after commit: there is
       nothing to derive during render, and useLayoutEffect applies it before
       paint, so the user never sees the intermediate position. */
    if (!menuOpen) {
      setMenuPosition(null);
      return;
    }
    positionMenu();
    /* eslint-enable react-hooks/set-state-in-effect */
  }, [menuOpen, positionMenu]);

  useEffect(() => {
    if (!menuOpen) return;

    function handleClickOutside(event: MouseEvent) {
      const target = event.target as Node;
      if (!menuRef.current?.contains(target) && !menuButtonRef.current?.contains(target)) {
        setMenuOpen(false);
      }
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setMenuOpen(false);
    }

    // Position is computed once per open; a scroll of any ancestor would
    // leave it misaligned, so close instead of tracking it.
    function handleScroll() {
      setMenuOpen(false);
    }

    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKeyDown);
    window.addEventListener("scroll", handleScroll, true);
    window.addEventListener("resize", positionMenu);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("scroll", handleScroll, true);
      window.removeEventListener("resize", positionMenu);
    };
  }, [menuOpen, positionMenu]);

  return (
    <>
      <button
        ref={menuButtonRef}
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setMenuOpen((open) => !open);
        }}
        disabled={busy}
        aria-label={triggerLabel}
        aria-expanded={menuOpen}
        aria-haspopup="menu"
        className={cn(
          "rounded p-1 text-aurum-text-3 opacity-0 transition hover:bg-aurum-surface-hover hover:text-aurum-text",
          "focus:opacity-100 focus:outline-none focus:ring-2 focus:ring-aurum-accent/50",
          "group-hover:opacity-100",
          menuOpen && "opacity-100",
          busy && "pointer-events-none opacity-0",
          triggerClassName
        )}
      >
        {busy ? (
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
        ) : (
          <MoreVertical className="h-4 w-4" aria-hidden="true" />
        )}
      </button>

      {menuOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            aria-label={menuLabel}
            style={{
              // Renders off-screen until positionMenu() has measured the real height:
              // gating the render on menuPosition would make the first measurement
              // always see offsetHeight 0 and defeat the upward flip.
              top: menuPosition?.top ?? -9999,
              left: menuPosition?.left ?? -9999,
              width: menuWidthPx,
            }}
            className="fixed z-50 rounded-card border border-aurum-border bg-aurum-surface p-1 shadow-card"
          >
            {items.map((item) => (
              <button
                key={item.key}
                type="button"
                role="menuitem"
                onClick={(e) => {
                  e.stopPropagation();
                  setMenuOpen(false);
                  item.onSelect();
                }}
                className={cn(
                  "flex w-full items-center gap-2 rounded px-3 py-2 text-left text-sm",
                  item.danger
                    ? "text-aurum-err-fg hover:bg-aurum-err-bg"
                    : "text-aurum-text hover:bg-aurum-surface-hover"
                )}
              >
                {item.icon} {item.label}
              </button>
            ))}
          </div>,
          document.body
        )}
    </>
  );
}
