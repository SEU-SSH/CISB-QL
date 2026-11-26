import cpp
import semmle.code.cpp.controlflow.Dominance

predicate stable(Variable v) {
  (v instanceof LocalVariable or v instanceof Parameter) and
  v.getType().getUnspecifiedType() instanceof PointerType and
  not exists(v.getAnAssignment()) and
  not exists(CrementOperation c | c.getOperand().getUnconverted().(VariableAccess).getTarget() = v) and
  not exists(AddressOfExpr a | a.getAddressable() = v)
}

predicate c1(Expr deref, Variable v) {
  stable(v) and not deref.isUnevaluated() and
  dominates(deref.getEnclosingFunction().getEntryPoint(), deref) and
  not exists(AddressOfExpr a | a.getOperand().getUnconverted() = deref) // IR C1.exclude_address
  and exists(Expr pointer |
    (
      pointer = deref.(PointerDereferenceExpr).getOperand() // IR C1.indirect
      or
      pointer = deref.(ArrayExpr).getArrayBase() // IR C1.subscript
    ) and
    pointer.getUnconverted().(VariableAccess).getTarget() = v // IR C1.carrier
  )
}

predicate c2(Expr check, Variable v) {
  stable(v) and exists(Expr pointer |
    (
      (
        exists(IfStmt s | s.getCondition().getUnconverted() = check) // IR C2.if_condition
        and (pointer = check or
          pointer = check.(NotExpr).getOperand() // IR C2.negated
        )
      ) or
      exists(Expr zero |
        zero.getUnconverted().(Literal).getValue().toInt() = 0 and
        exists(EqualityOperation cmp | cmp = check and (cmp.getLeftOperand() = pointer and cmp.getRightOperand() = zero or cmp.getRightOperand() = pointer and cmp.getLeftOperand() = zero)) // IR C2.comparison
      )
    ) and
    pointer.getUnconverted().(VariableAccess).getTarget() = v // IR C2.carrier
  )
}

predicate c3(Expr deref, Expr check) {
  deref.getEnclosingFunction() = check.getEnclosingFunction() and
  deref != check and
  dominates(deref, check) // IR C3.order
}

from Expr check, Expr deref, Variable v
where c1(deref, v) and c2(check, v) and c3(deref, check)
select check, deref, "source-pattern candidate"
