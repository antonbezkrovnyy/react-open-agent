import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Badge, formatDuration, formatNumber } from "./ui";

describe("formatting", () => {
  it("formats numbers and durations", () => {
    expect(formatNumber(1763)).toMatch(/1\s?763/);
    expect(formatNumber(null)).toBe("0");
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(1.5)).toBe("1.5 с");
    expect(formatDuration(65)).toBe("1 мин 5 с");
  });
});

describe("Badge", () => {
  it("derives a tone from the content when none is given", () => {
    const { rerender } = render(<Badge>denied</Badge>);
    expect(screen.getByText("denied")).toHaveClass("badge-danger");
    rerender(<Badge>covered</Badge>);
    expect(screen.getByText("covered")).toHaveClass("badge-success");
    rerender(<Badge>composite</Badge>);
    expect(screen.getByText("composite")).toHaveClass("badge-violet");
    rerender(<Badge>other</Badge>);
    expect(screen.getByText("other")).toHaveClass("badge-neutral");
  });

  it("honours an explicit tone", () => {
    render(<Badge tone="info">custom</Badge>);
    expect(screen.getByText("custom")).toHaveClass("badge-info");
  });
});
