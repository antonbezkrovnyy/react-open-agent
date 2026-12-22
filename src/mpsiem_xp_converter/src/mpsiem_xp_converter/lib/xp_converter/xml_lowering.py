"""Prepare XML-specific XP access semantics in the AST before VRL emission.

``RuleInfo.from_ast`` calls this pass for each XML rule independently, including
XML subformulas of non-XML parents. The input is the parser's source AST; the
output is that same tree with XML-bound accesses replaced by ``xml_get`` calls.
The common emitter subsequently turns these calls into ``mp_xml_get`` in VRL.

"Lowering" means expressing an implicit XP operation as explicit operations at
a lower abstraction level. The three representations of one access are::

    XP:            $root["child"][0]
    Prepared AST:  AstFunc("xml_get", [base_expression, path_expression])
    Emitted VRL:   mp_xml_get(."$root", ["child","!"])

The parser decides which XP expressions are syntactically valid. This module
validates the XML format pattern and integer literals, then prepares XML paths.
The emitter produces VRL text. XML decoding and getter evaluation happen later
in the runtime: this module never reads an XML event or computes field values.

The format pattern determines the binding: ``Task.Actions`` binds ``$Task``;
an empty pattern binds no variable. Binding is a property of the rule's syntax,
not of values assigned at runtime. A saved XML node in another variable uses
ordinary Index, while overwriting the bound variable preserves its XML access
semantics. XML variables remain in the event namespace; the caller skips local
variable processing for XML rules.

For the bound variable, the pass removes syntactic integer-zero selectors and
adds an explicit terminal ``!`` when native XP implicitly extracts element text.
A dynamic final selector preserves the selected node. For ``XML = 'root'``::

    $root["child"][0] -> mp_xml_get(."$root", ["child", "!"])
    $root[$key]       -> mp_xml_get(."$root", [."$key"])
    $saved["child"]   -> mp_get(."$saved", ["child"])

The examples show emitted expressions after the later VRL stage. At the getter
level, before output-field casts, ``<root><child>hello</child></root>`` illustrates
why static and dynamic final selectors differ::

    XML = 'root'
    $key = "child"
    $text = $root["child"]    # getter returns "hello" through ["child", "!"]
    $node = $root[$key]       # getter returns the node {"!": "hello"}
    reason = $node["!"]      # ordinary mp_get explicitly reads its text

Assigning "child" to $key does not make $key a syntactic string literal. Binding
and static-path classification are based on the parsed formula, not dataflow.

Ordinary accesses retain their source ``AstConst.value/path`` for the emitter's
common ``mp_get`` handling. Their children still require traversal because an
ordinary selector, function argument or array item can contain an XML access.
Regression cases live in ``tests/normalization_rules/test_xml.py``; original XP
formulas and native answers are preserved under ``tests/fixtures/xml``.
"""
import re

from .ast import *

# These fragments describe the format string, not the XML document. Whitespace
# is explicit so that accepted separators match the runtime's structured syntax.
_BLANK = r"[ \t\r\n\f]*"
_ID = r"[A-Za-z_$][A-Za-z0-9_$]*"
# One quoted literal, including supported escaped characters. Quotes and escape
# sequences are recognized here; their contents do not need decoding for binding.
_STRING = r"\"(?:[^\"\\]|\\(?:[0-7]{1,3}|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|[^0-7xuU]))*\"|'(?:[^'\\]|\\(?:[0-7]{1,3}|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|[^0-7xuU]))*'"
# A structured pattern is a dotted identifier path with an optional literal
# equality predicate. This recognizes the accepted source syntax, not XPath.
_PATTERN = re.compile(
    rf"{_BLANK}(?P<path>{_ID}(?:{_BLANK}\.{_BLANK}{_ID})*)"
    rf"(?:{_BLANK}={_BLANK}(?:(?P<number>[0-9]+)|(?ai:true|false|null)|{_STRING}))?{_BLANK}"
)


def xml_binding(pattern: str) -> str | None:
    """Validate the structured XML pattern and return its bound variable name.

    ``Task``, ``Task.Actions`` and ``Task.Version="1.2"`` all bind ``$Task``.
    The predicate's value does not participate in binding; the original pattern
    remains unchanged for the runtime's format matcher. Reserved literal names
    cannot be path components, and a numeric predicate must fit nonnegative i64.

    A blank pattern is valid and returns ``None``. That means no XML binding,
    not a non-XML rule: the caller must still traverse and validate its literals.
    An invalid pattern raises ``UnsupportedException`` before AST traversal.

    Input pattern examples (the surrounding XP format-string quotes are already
    removed by the lexer)::

        Pattern                         Result
        "" or whitespace only           None
        root                            "$root"
        root.child                      "$root"
        root.child = 'hello'            "$root"
        root = true                     "$root"
        root = null                     "$root"
        Root.Child                      "$Root"  (case is preserved)
        root = 0007                     "$root"  (pattern stays unchanged)

    Invalid examples all produce the same unsupported-pattern diagnostic::

        root/child                      # XPath-style separator
        root[0]                         # Index syntax inside the pattern
        root child                      # two paths
        true                            # reserved literal used as a path
        root.false                      # reserved component later in a path
        root = 9223372036854775808      # one above the supported i64 maximum

    Validation applies to the entire selected pattern before its first path
    component is returned. For example, a valid root name does not make an
    invalid trailing component or predicate acceptable.
    """
    if re.fullmatch(_BLANK, pattern):
        return None
    match = _PATTERN.fullmatch(pattern)
    if match is None:
        raise UnsupportedException("Неподдерживаемая форматная строка XML")
    # Compare normalized decimal text to avoid parsing an arbitrarily long int.
    # This validation does not normalize or replace the caller's pattern.
    number = (match["number"] or "0").lstrip("0") or "0"
    if len(number) > 19 or (len(number) == 19 and number > "9223372036854775807"):
        raise UnsupportedException("Неподдерживаемая форматная строка XML")
    parts = re.split(r"[ \t\r\n\f]*\.[ \t\r\n\f]*", match["path"])
    if any(part.lower() in ("true", "false", "null") for part in parts):
        raise UnsupportedException("Неподдерживаемая форматная строка XML")
    # The whole pattern controls runtime matching, but only its first component
    # controls XP variable binding: root.child still exposes $root, not $root.child.
    return "$" + parts[0]


def _expr(value):
    """Wrap a value as the expression node required by function/array arguments.

    Used for both the getter's base variable and its array of path expressions.

    AstFunc.args and AstArr.items accept expression/term nodes. A raw AstVar,
    AstArr or string must therefore be wrapped before becoming an argument::

        base_expr = _expr(AstVar("$root"))
        path_expr = _expr(AstArr([_expr("child"), _expr("!")]))
        call = AstFunc("xml_get", [base_expr, path_expr])

    Each wrapper is AstTerm(AstConst(value)) with an empty AstConst.path and no
    unary operations. This constructs syntax; it does not look up the variable,
    evaluate a getter or convert its value to a string.
    """
    return AstTerm(AstConst(value))


def _literal(expr):
    """Return a syntactic str/int selector, or ``None`` for other expressions.

    This classifies source syntax without evaluating it. Parentheses preserve
    the literal node, and the parser discards unary plus, so ``(0)`` and ``+0``
    are static zero. Unary minus/not remain in ``unary_operators``: even ``--0``
    is dynamic, as are arithmetic, variables and function calls. An indexed
    constant also does not qualify as a bare literal.

    Exact value types deliberately exclude bool, although Python's bool is an
    int subclass. ``None`` denotes the absence of a static str/int here, not an
    evaluated XP null; bool/null selectors consequently receive no implicit !.

    The input is the AST expression *inside* one pair of brackets. Examples::

        Selector source                 Classification returned here
        ["child"]                       "child"
        [("child")]                     "child"
        [+"child"]                      "child"
        [0], [(0)], [+0]                 0
        [1]                             1
        [-0], [--0]                     None (unary operations are retained)
        [1-1]                           None (no constant folding)
        [$key]                          None (no value propagation)
        [lower("CHILD")]                None (no function evaluation)
        [false], [null]                 None (neither is a str/int literal)

    Parentheses are recorded as an expression property and deliberately do not
    prevent literal recognition. ``unary_operators`` does prevent it: two minus
    operators remain two operations even if they would cancel for some values.
    """
    if (isinstance(expr, AstTerm) and not expr.unary_operators
            and isinstance(expr.node, AstConst)
            and not expr.node.path and type(expr.node.value) in (str, int)):
        return expr.node.value
    return None


def lower_xml_rule(rule: AstRule) -> None:
    """Rewrite XML-bound reads in one parsed rule's COND and body in place.

    The caller must select an XML ``AstRule`` with a format string. Binding is
    derived once from that selected pattern and shared by the recursive visitor.
    Parent rules and subformulas are prepared separately, so their formats and
    bindings cannot leak into this traversal.

    For every ``AstConst``, validate i64 literals, capture syntactic selectors,
    visit the original children, and then prepare/rewrite the current access if
    its variable name matches the binding. Only reads are rewritten: assignment
    targets and ordinary bases retain their roles. Unary operations stay on
    their existing expression/term wrappers in their original order.

    The pass returns ``None`` and mutates the supplied source tree. It is meant
    to run once before emission; repeated VRL generation uses the prepared AST
    without applying this pass again. COND is traversed before body. Pattern and
    i64 errors propagate to the converter, which records failure for the owning
    rule; an invalid child therefore fails its parent without affecting peers.

    Worked example for ``XML = 'root'`` and ``reason = $root["child"][0]``::

        Source AstConst:
            value    = AstVar("$root")
            path     = [_expr("child"), _expr(0)]

        Before traversing selector expressions:
            binding  = "$root"
            static   = ["child", 0]
            # After static zero removal, terminal = "child".

        After preparing the XML path:
            path     = [_expr("child"), _expr("!")]

        Rewritten AstConst:
            value    = AstFunc("xml_get", [
                           _expr(AstVar("$root")),
                           _expr(AstArr(path)),
                       ])
            path     = []

        Later VRL:
            ."reason" = mp_xml_get(."$root", ["child","!"])

    Path examples below assume the same binding. The last column is the fully
    explicit path sent to mp_xml_get; a dynamic last segment adds no implicit !::

        XP read                         Prepared VRL path
        $root                           ["!"]
        $root["child"]                  ["child","!"]
        $root["child"][0]               ["child","!"]
        $root["child"][(0)]             ["child","!"]
        $root["child"][+0]              ["child","!"]
        $root["child"][-0]              ["child",mp_uminus(0)]
        $root["child"][--0]             ["child",mp_uminus(mp_uminus(0))]
        $root["child"][1]               ["child",1,"!"]
        $root["child"][1-1]             ["child",mp_sub(1, 1)]
        $root["child"][false]           ["child",false]
        $root["child"][null]            ["child",null]
        $root[$key]                     [."$key"]
        $root[$key]["leaf"]             [."$key","leaf","!"]
        $root["child"]["!"]             ["child","!"]
        $root["child"]["@name"]         ["child","@name"]
        $root["@name"][0]               ["@name"]
        $root["child"]["!"][0]          ["child","!"]
        $root[$key][0]                  [."$key"]
        $root[0], $root/0               []  # source selectors removed, keep node
        $["root"]["child"][0]          ["child","!"]

    These examples describe source classification and generated operations;
    runtime evaluation of unary operators remains the runtime's responsibility.

    Ordinary reads in an XML rule keep their original access representation::

        $saved[0]["!"]  -> mp_get(."$saved", [0, "!"])
        json(...)["k"]  -> mp_get(mp_json(...), ["k"])
        $root.child     -> ."$root.child"  # a distinct variable name

    Assignments do not transfer or remove the syntactic binding::

        $saved = $root[$key]  # XML-bound read, saved as an ordinary value
        reason = $saved["!"]  # ordinary mp_get; its [0], if any, would remain
        $root = "replacement" # assignment target is not rewritten
        reason = $root       # still an XML-bound read through ["!"]

    Format scope belongs to one rule. An EVENTLOG parent can use ordinary
    $Data["TaskContent"] and pass it to an XML child. That child derives its own
    binding from its own pattern; a JSON child likewise keeps ordinary access.
    Even ``XML = ''`` keeps this pass's i64 validation and the caller's XML event
    namespace policy, although no read can match an XML binding in that rule.

    Parser errors, such as a direct literal Index or a non-STRING first root
    selector, occur before this pass. Here, an invalid selected XML pattern and
    an out-of-range integer literal are distinct UnsupportedException failures.
    The latter is checked throughout COND/body, including ordinary selectors,
    function arguments, arrays and control-flow branches.

    Applying this pass again is not an idempotent operation: a generated getter
    contains a bare bound variable as its first argument, which another traversal
    could reinterpret as a new XML read. Emit the prepared tree repeatedly when
    needed, rather than running lowering repeatedly on the same tree.
    """
    assert rule.grok is not None
    binding = xml_binding(rule.grok.pattern)

    def lower(node):
        """Visit existing children before replacing an XML-bound access node.

        For an AstConst, static-selector classification happens before child
        visits, while rewriting happens after them. This preserves source syntax
        and lets nested XML reads work inside ordinary expressions. Other node
        kinds only route traversal and retain their own structure/properties.
        """
        if node is None or isinstance(node, AstDrop):
            # Missing COND/else/body is normal. DROP has no expression children;
            # its eventual translation to VRL abort belongs to the emitter.
            return
        if isinstance(node, AstBlock):
            # Preserve instruction order; this pass executes none of them.
            for chunk in node.chunks:
                lower(chunk)
        elif isinstance(node, AstStatement):
            # A write to the bound name must remain a write, not text extraction.
            lower(node.expr)
        elif isinstance(node, AstExpr):
            # Example: $root["child"] == "x" rewrites the XML read on the
            # left while keeping the comparison node and right literal intact.
            lower(node.lhs_node)
            lower(node.rhs_node)
        elif isinstance(node, AstTerm):
            # For not $root["child"], rewrite only the inner read. The term's
            # unary_operators still make the emitter wrap it in mp_not(...).
            lower(node.node)
        elif isinstance(node, AstConst):
            value, path = node.value, node.path
            # 1. Validate every integer literal in this XML rule, including
            # ordinary expressions and rules with an empty/unbound pattern.
            # This checks the stored AstConst.value before any surrounding
            # unary expression is evaluated; unary operations stay on wrappers.
            if type(value) is int and not -(2**63) <= value < 2**63:
                raise UnsupportedException("XML: целочисленный литерал вне диапазона i64")
            # 2. Snapshot source syntax before lowering nested selectors.
            static = [_literal(item) for item in path]
            # Examples of these parallel snapshots:
            #   ["child"][0]    -> static=["child", 0]
            #   ["child"][$i]   -> static=["child", None]
            #   bare $root      -> static=[]
            # 3. Traverse children even when the current base is ordinary:
            # $saved[$root["child"]] contains an inner XML-bound access.
            for item in path:
                lower(item)
            if isinstance(value, AstFunc):
                # coalesce($root["child"], "fallback") needs lowering inside
                # its arguments, even though the function itself is ordinary.
                for arg in value.args:
                    lower(arg)
            elif isinstance(value, AstArr):
                # [$root["child"], $saved["k"]] contains one XML read and one
                # ordinary read. The array and the second access keep their kind.
                for item in value.items:
                    lower(item)
            # 4. Match a syntactic variable binding; assignments do not change
            # it, and an XML-derived value in another variable does not gain it.
            is_xml = False
            if isinstance(value, AstVar):
                if value.id == "$":
                    # The parser stores $["root"][...] as AstVar("$") plus a
                    # guaranteed first STRING selector. Resolve that name only
                    # in local variables here. An ordinary root AST is left for
                    # the common emitter; only a bound root is rewritten below.
                    name = static[0]
                    assert isinstance(name, str)
                    value = AstVar("$" + name)
                    path, static = path[1:], static[1:]
                    # $["root"]["child"] now has a candidate base $root and
                    # a remaining path ["child"]. $["root"] alone has no suffix.
                is_xml = value.id == binding
            if is_xml:
                # 5. Remove only syntactic integer zeros. Dynamic zero-valued
                # expressions (-0, --0, 1-1, $index) retain their selectors.
                had_selectors = bool(path)
                remaining = [(item, literal) for item, literal in zip(path, static)
                             if not (type(literal) is int and literal == 0)]
                path = [item for item, _ in remaining]
                # zip keeps each original selector paired with its snapshot;
                # after root-name stripping, both lists describe the same suffix.
                # ["a"][0]["b"][0] therefore becomes ["a"]["b"].
                # Decide text extraction after removing zeros. A trailing [0]
                # must not turn an attribute, explicit ! or dynamic selector
                # into element text access. A bare binding reads root text;
                # explicit all-zero selectors instead preserve the root node.
                terminal = remaining[-1][1] if remaining else (None if had_selectors else "")
                # The final remaining static str/int implies text extraction.
                # Explicit ! and @attributes already select their final value;
                # a dynamic final selector keeps the node with no implicit !.
                if (type(terminal) is int or
                        (type(terminal) is str and terminal != "!" and not terminal.startswith("@"))):
                    path = path + [_expr("!")]
                # $root[$key][0] has terminal=None even when runtime $key
                # happens to contain the string "child".
            if is_xml:
                # 6. Encode XML semantics as an ordinary function-call AST.
                # Its arguments hold the base and the fully prepared path;
                # clearing node.path avoids an extra ordinary mp_get wrapper.
                # Generated arguments are not revisited during this pass.
                # The synthetic bare base $root is the getter's input value;
                # recursively lowering it here would add an unwanted getter.
                node.value = AstFunc("xml_get", [
                    _expr(value), _expr(AstArr(path)),
                ])
                node.path = []
        elif isinstance(node, AstIf):
            # Visit every source branch, regardless of runtime reachability:
            # if $root["flag"] == "yes" then reason=$root["child"] endif.
            lower(node.condition)
            lower(node.body)
            for branch in node.elif_branches or []:
                lower(branch.condition)
                lower(branch.body)
            lower(node.else_branch)
        elif isinstance(node, AstSwitch):
            # Case values are expressions too, so both a case selector and its
            # body can contain XML reads. Branch selection happens at runtime.
            lower(node.condition)
            for branch in node.branches or []:
                lower(branch.value)
                lower(branch.body)
        else:
            # A new AST kind needs an explicit traversal decision; silently
            # skipping it could leave nested XML reads with ordinary semantics.
            raise ConverterException(f"Неизвестный узел XML: {type(node).__name__}")

    # Use the same rule-local binding for selection and execution expressions.
    lower(rule.condition)
    lower(rule.body)
