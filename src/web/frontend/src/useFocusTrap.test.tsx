import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useFocusTrap } from "./useFocusTrap";

function Dialog({ onClose }: { onClose: () => void }) {
  const ref = useFocusTrap<HTMLDivElement>(true, onClose);
  return <div ref={ref} tabIndex={-1}><button>first</button><button>last</button></div>;
}

describe("useFocusTrap", () => {
  it("focuses the first control on mount", () => {
    render(<Dialog onClose={() => {}} />);
    expect(screen.getByText("first")).toHaveFocus();
  });

  it("wraps Tab from the last control to the first", () => {
    render(<Dialog onClose={() => {}} />);
    screen.getByText("last").focus();
    fireEvent.keyDown(screen.getByText("last"), { key: "Tab" });
    expect(screen.getByText("first")).toHaveFocus();
  });

  it("wraps Shift+Tab from the first control to the last", () => {
    render(<Dialog onClose={() => {}} />);
    fireEvent.keyDown(screen.getByText("first"), { key: "Tab", shiftKey: true });
    expect(screen.getByText("last")).toHaveFocus();
  });

  it("calls onClose on Escape", () => {
    const onClose = vi.fn();
    render(<Dialog onClose={onClose} />);
    fireEvent.keyDown(screen.getByText("first"), { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("restores the previous focus on unmount", () => {
    const outside = document.createElement("button");
    document.body.append(outside);
    outside.focus();
    const { unmount } = render(<Dialog onClose={() => {}} />);
    expect(screen.getByText("first")).toHaveFocus();
    unmount();
    expect(outside).toHaveFocus();
    outside.remove();
  });
});
