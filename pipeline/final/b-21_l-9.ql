import cpp
import semmle.code.cpp.controlflow.Dominance

predicate valueOf(Expr e, Variable v) {
  e.getUnconverted().(VariableAccess).getTarget() = v
}

predicate stable(Variable v) {
  v instanceof LocalVariable and
  (v.getUnspecifiedType() instanceof ArrayType or count(v.getAnAssignedValue()) = 1) and
  not exists(Assignment a | a = v.getAnAssignment() and not a instanceof AssignExpr) and
  not exists(CrementOperation c | valueOf(c.getOperand(), v)) and
  not exists(AddressOfExpr a | a.getAddressable() = v)
}

predicate base(Variable v, Variable original) {
  stable(v) and stable(original) and
  (v = original or valueOf(v.getAnAssignedValue(), original))
}

predicate objectFor(Variable v, Element obj) {
  exists(Variable original |
    base(v, original) and
    (obj = original and original.getUnspecifiedType() instanceof ArrayType
     or obj = original.getAnAssignedValue().getUnconverted().(FunctionCall) and
        obj.(FunctionCall).getTarget().getName() = "malloc")
  )
}

predicate sameObject(Expr e, Element obj) {
  exists(Variable v | valueOf(e, v) and objectFor(v, obj))
}

predicate endFor(FunctionCall wipe, Element obj, ControlFlowNode end) {
  (exists(FunctionCall release |
    obj instanceof FunctionCall and release = end and
    release.getTarget().getName() = "free" and sameObject(release.getArgument(0), obj) and
    release.getEnclosingFunction() = wipe.getEnclosingFunction()
  ) or obj instanceof Variable and end = wipe.getEnclosingFunction()) and
  dominates(wipe, end)
}

predicate observes(Expr use, Element obj) {
  sameObject(use.(PointerDereferenceExpr).getOperand(), obj)
  or sameObject(use.(ArrayExpr).getArrayBase(), obj)
  or exists(FunctionCall call, Expr arg |
    use = call and arg = call.getAnArgument() and sameObject(arg, obj) and
    not call.getTarget().getName() = ["free", "memset", "explicit_bzero"]
  )
}

predicate c1(FunctionCall wipe, Element obj) {
  wipe.fromSource() and
  (wipe.getTarget().getName() = "memset" and
   wipe.getArgument(1).getUnconverted().(Literal).getValue().toInt() = 0
   or wipe.getTarget().getName() = "explicit_bzero") and
  exists(Variable v |
    valueOf(wipe.getArgument(0), v) and objectFor(v, obj) and // IR C1.destination
    (v.getUnspecifiedType() instanceof ArrayType or dominates(v.getAnAssignedValue(), wipe))
  )
}

predicate c2(FunctionCall wipe, Element obj) {
  exists(ControlFlowNode end |
    endFor(wipe, obj, end) and
    not exists(Expr use |
      use.getEnclosingFunction() = wipe.getEnclosingFunction() and observes(use, obj) and
      dominates(wipe, use) and not dominates(end, use) // IR C2.order
    )
  )
}

predicate c3(FunctionCall wipe) {
  not wipe.getTarget().getName() = "explicit_bzero" // IR C3.preserved_api
}
predicate matches(FunctionCall wipe, Element obj) {
  c1(wipe, obj) and c2(wipe, obj) and c3(wipe)
}

from FunctionCall wipe, Element obj
where matches(wipe, obj)
select wipe, obj, "source-pattern candidate"
