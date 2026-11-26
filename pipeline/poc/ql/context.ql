/**
 * @name PoC context for CISB query hits
 * @description Locates the function enclosing each query entity and collects the facts
 *              needed to rebuild its translation unit and to explain the source relation.
 * @kind table
 * @id cisb/poc-context
 */

import cpp
import semmle.code.cpp.dataflow.new.TaintTracking
import semmle.code.cpp.controlflow.Guards

/** One row per query entity: hit id, role, absolute path and exact source range. */
external predicate target(string id, string role, string path, int sl, int sc, int el, int ec);

Element entity(string id, string role) {
  exists(string path, int sl, int sc, int el, int ec, Location l |
    target(id, role, path, sl, sc, el, ec) and
    l = result.getLocation() and
    l.getFile().getAbsolutePath() = path and
    l.getStartLine() = sl and
    l.getStartColumn() = sc and
    l.getEndLine() = el and
    l.getEndColumn() = ec and
    (
      result instanceof Expr and not result instanceof Conversion
      or
      result instanceof Variable
    )
  )
}

Function enclosing(Element e) {
  result = e.(Expr).getEnclosingFunction() or result = e.(LocalVariable).getFunction()
}

Function targetFunction(string id) { result = enclosing(entity(id, _)) }

predicate includes(File a, File b) {
  exists(Include i | i.getFile() = a and i.getIncludedFile() = b)
}

/** Variables whose value an entity reads or is assigned from the entity (e.g. p = malloc(..)). */
Variable entityVar(Element e) {
  result = e.(Expr).getAChild*().(VariableAccess).getTarget()
  or
  result.getAnAssignedValue().getUnconverted() = e
  or
  result = e
}

query predicate targets(
  string id, string role, string cls, string func, string file, int fstart, int fend,
  string linkage, string inlined
) {
  exists(Element e, Function f | e = entity(id, role) and f = enclosing(e) |
    cls = e.getAPrimaryQlClass() and
    func = f.getName() and
    file = f.getDefinitionLocation().getFile().getAbsolutePath() and
    fstart = f.getDefinitionLocation().getStartLine() and
    fend = f.getBlock().getLocation().getEndLine() and
    (if f.isStatic() then linkage = "static" else linkage = "extern") and
    (if f.isInline() then inlined = "inline" else inlined = "")
  )
}

/** Main files of compilations that contain the target function. */
query predicate units(string id, string tu) {
  exists(Function f, File t, Compilation c | f = targetFunction(id) and c.getAFileCompiled() = t |
    (t = f.getDefinitionLocation().getFile() or includes+(t, f.getDefinitionLocation().getFile())) and
    tu = t.getAbsolutePath()
  )
}

File tuFile(string tu) { units(_, tu) and result.getAbsolutePath() = tu }

/** Recorded compiler arguments, one row per distinct compilation of a unit. */
query predicate compileArgs(string tu, string mode, string args) {
  exists(Compilation c | c.getAFileCompiled() = tuFile(tu) |
    (if c.buildModeNone() then mode = "none" else mode = "traced") and
    args = concat(int j, string a | a = c.getArgument(j) | a, "\n" order by j)
  )
}

/** Include directives reachable from a unit, used to infer -I directories. */
query predicate includeEdges(string tu, string includer, string text, string included) {
  exists(File t, Include i | t = tuFile(tu) and (i.getFile() = t or includes+(t, i.getFile())) |
    includer = i.getFile().getAbsolutePath() and
    text = i.getIncludeText() and
    included = i.getIncludedFile().getAbsolutePath()
  )
}

query predicate macros(string id, string name, string file, int line, string head, string body) {
  exists(MacroInvocation mi, Macro m |
    mi.getEnclosingFunction() = targetFunction(id) and m = mi.getMacro()
  |
    name = m.getName() and
    file = m.getFile().getAbsolutePath() and
    line = m.getLocation().getStartLine() and
    head = m.getHead() and
    body = m.getBody()
  )
}

/**
 * Source lines related to the entities inside the enclosing function:
 * entity lines, local taint sources (data), parameters, controlling guards and all
 * accesses to the variables involved (var).
 */
query predicate slice(string id, string role, string kind, string file, int line) {
  exists(Element e, Function f | e = entity(id, role) and f = enclosing(e) |
    kind = "entity" and
    file = e.getFile().getAbsolutePath() and
    line = e.getLocation().getStartLine()
    or
    kind = "data" and
    exists(Expr src, Expr sink |
      sink = e.(Expr).getAChild*() and
      src.getEnclosingFunction() = f and
      not src instanceof VariableAccess and
      TaintTracking::localTaint(DataFlow::exprNode(src), DataFlow::exprNode(sink)) and
      file = src.getFile().getAbsolutePath() and
      line = src.getLocation().getStartLine()
    )
    or
    kind = "param" and
    exists(Parameter p, Expr sink |
      sink = e.(Expr).getAChild*() and
      TaintTracking::localTaint(DataFlow::parameterNode(p), DataFlow::exprNode(sink)) and
      file = p.getFile().getAbsolutePath() and
      line = p.getLocation().getStartLine()
    )
    or
    kind = "control" and
    exists(GuardCondition g |
      g.controls(e.(ControlFlowNode).getBasicBlock(), _) and
      file = g.getFile().getAbsolutePath() and
      line = g.getLocation().getStartLine()
    )
    or
    kind = "var" and
    exists(VariableAccess va |
      va.getTarget() = entityVar(e) and
      va.getEnclosingFunction() = f and
      file = va.getFile().getAbsolutePath() and
      line = va.getLocation().getStartLine()
    )
  )
}
