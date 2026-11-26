import cpp
import semmle.code.cpp.controlflow.Dominance

predicate valueOf(Expr e, Variable v) {
  e.getUnconverted().(VariableAccess).getTarget() = v
}

predicate stable(Variable v) {
  (v instanceof LocalVariable or v instanceof Parameter) and
  not exists(v.getAnAssignment()) and
  not exists(CrementOperation c | valueOf(c.getOperand(), v)) and
  not exists(AddressOfExpr a | a.getAddressable() = v)
}

predicate c1(FunctionCall call, Function impl) {
  call.getTarget() = impl and impl.getName() = "memset" and // IR C1.implementation
  impl.getNumberOfParameters() = 3 and exists(impl.getBlock()) and
  call.getEnclosingFunction() != impl
}

predicate c2(Function impl) {
  exists(ReturnStmt ret, PointerAddExpr offset |
    ret.getEnclosingFunction() = impl and ret.getExpr().getUnconverted() = offset and
    valueOf(offset.getLeftOperand(), impl.getParameter(0)) and // IR C2.return_base
    (valueOf(offset.getRightOperand(), impl.getParameter(2)) or // IR C2.return_delta
     offset.getRightOperand().getUnconverted().(Literal).getValue().toInt() > 0) // IR C2.return_delta
  )
}

predicate c3(FunctionCall call) {
  exists(Variable v, Expr use |
    valueOf(call.getArgument(0), v) and stable(v) and
    (valueOf(use.(PointerDereferenceExpr).getOperand(), v)
     or valueOf(use.(ArrayExpr).getArrayBase(), v)) and
    use.getEnclosingFunction() = call.getEnclosingFunction() and dominates(call, use) // IR C3.order
  )
}
predicate matches(FunctionCall call, Function impl) {
  c1(call, impl) and c2(impl) and c3(call)
}

from FunctionCall call, Function impl
where matches(call, impl)
select call, impl, "source-pattern candidate"
