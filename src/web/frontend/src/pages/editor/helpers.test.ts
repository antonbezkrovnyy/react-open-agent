import { describe, expect, it } from "vitest";
import type { ComponentItem, ParserItem, PreviewResult } from "../../types";
import {
  capturedField,
  capturesFor,
  codecTracePaths,
  componentPayload,
  componentsForParser,
  definitionDescription,
  emptyComponent,
  grammarReferences,
  isJsonObject,
  jsonStringPaths,
  newComponentName,
  newField,
  splitLines,
} from "./helpers";

describe("splitLines", () => {
  it("drops empty lines and normalizes CRLF", () => {
    expect(splitLines("a\r\n\nb\n")).toEqual(["a", "b"]);
  });
});

describe("newComponentName", () => {
  it("normalizes a requested name", () => {
    expect(newComponentName("my component!")).toBe("MY_COMPONENT_");
  });

  it("prefixes names that do not start with a letter", () => {
    expect(newComponentName("1field")).toBe("CUSTOM_1FIELD");
  });

  it("falls back for empty input", () => {
    expect(newComponentName("   ")).toBe("CUSTOM_COMPONENT");
  });
});

describe("emptyComponent", () => {
  it("starts composites as tree components", () => {
    const composite = emptyComponent("composite");
    expect(composite.syntax).toBe("tree");
    expect(composite.pattern).toBe("");
  });

  it("starts literals with values and without a pattern", () => {
    const literal = emptyComponent("literal");
    expect(literal.values).toEqual([]);
    expect(literal.pattern).toBeNull();
  });
});

describe("fields", () => {
  it("derives source and type", () => {
    expect(newField("src").source).toBe("$.src");
    expect(capturedField("port", 22).type).toBe("integer");
    expect(capturedField("flag", true).type).toBe("boolean");
    expect(capturedField("meta", { a: 1 }).type).toBe("json");
    expect(capturedField("name", "x").type).toBe("string");
  });
});

describe("componentPayload", () => {
  it("projects each component kind onto the save contract", () => {
    const atom = { ...emptyComponent("atom"), name: "COUNT", pattern: "\\d+", positive_examples: ["1"], negative_examples: ["x"] };
    expect(componentPayload(atom)).toEqual({
      name: "COUNT",
      description: "",
      positive_examples: ["1"],
      negative_examples: ["x"],
      pattern: "\\d+",
    });
    expect(componentPayload({ ...emptyComponent("composite"), name: "ROOT", pattern: "%{COUNT}" })).toMatchObject({ syntax: "tree" });
    expect(componentPayload({ ...emptyComponent("literal"), name: "SP", values: [" "] })).toMatchObject({ values: [" "] });
  });
});

describe("grammarReferences", () => {
  it("returns references only when they cover the whole pattern", () => {
    expect(grammarReferences("%{A:x}%{B}")).toEqual([
      { name: "A", alias: "x", raw: "%{A:x}" },
      { name: "B", alias: undefined, raw: "%{B}" },
    ]);
  });

  it("rejects raw fragments between references", () => {
    expect(grammarReferences("%{A} text")).toEqual([]);
  });
});

describe("json helpers", () => {
  it("detects only JSON objects", () => {
    expect(isJsonObject('{"a":1}')).toBe(true);
    expect(isJsonObject("[]")).toBe(false);
    expect(isJsonObject("nope")).toBe(false);
  });

  it("lists paths to string values", () => {
    expect(jsonStringPaths('{"a":"x","b":[1,"y"]}')).toEqual(["/a", "/b/1"]);
  });
});

describe("capturesFor", () => {
  it("collects nested capture aliases", () => {
    const components: ComponentItem[] = [
      { ...emptyComponent("composite"), name: "ROOT", pattern: "%{CHILD:root_capture}" },
      { ...emptyComponent("composite"), name: "CHILD", pattern: "%{ATOM:child_capture}" },
      { ...emptyComponent("atom"), name: "ATOM", pattern: "x" },
    ];
    expect(capturesFor("ROOT", components)).toEqual(["root_capture", "child_capture"]);
  });
});

describe("componentsForParser", () => {
  it("returns the dependency closure used by parser layers", () => {
    const components: ComponentItem[] = [
      { ...emptyComponent("composite"), name: "ROOT", pattern: "%{CHILD}", dependencies: { CHILD: "hash" } },
      { ...emptyComponent("composite"), name: "CHILD", pattern: "%{ATOM}" },
      { ...emptyComponent("atom"), name: "ATOM", pattern: "x" },
      { ...emptyComponent("atom"), name: "UNUSED", pattern: "y" },
    ];
    const parser = { layers: [{ composite: "ROOT" }] } as ParserItem;
    expect(componentsForParser(parser, components).map((item) => item.name)).toEqual(["ROOT", "CHILD", "ATOM"]);
  });
});

describe("definitionDescription", () => {
  it("reads the description from the diff payload", () => {
    expect(definitionDescription({ kind: "atom", name: "A", status: "changed", before: null, after: { description: "new" } })).toBe("new");
    expect(definitionDescription({ kind: "atom", name: "A", status: "removed", before: { description: "old" }, after: null })).toBe("old");
    expect(definitionDescription({ kind: "atom", name: "A", status: "added", before: null, after: "plain" })).toBe("");
  });
});

describe("codecTracePaths", () => {
  it("reads string paths from the last codec trace entry", () => {
    const preview = {
      state_hash: "h",
      result: {
        ok: true,
        trace: [
          { kind: "pattern", captures: { ignored: "x" } },
          { kind: "codec", captures: { message: "hello", nested: { a: "b" } } },
        ],
      },
    } as PreviewResult;
    expect(codecTracePaths(preview)).toEqual(["/message", "/nested/a"]);
  });

  it("returns an empty list without a codec trace", () => {
    expect(codecTracePaths(null)).toEqual([]);
  });
});
