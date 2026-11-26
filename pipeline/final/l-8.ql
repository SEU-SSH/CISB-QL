import cpp
import semmle.code.cpp.controlflow.Dominance
import semmle.code.cpp.dataflow.new.DataFlow
import semmle.code.cpp.rangeanalysis.SimpleRangeAnalysis

predicate safeMask(LShiftExpr shift) {
  exists(Expr amount, BitwiseAndExpr operation, int mask, int width |
    amount = shift.getRightOperand().getFullyConverted() and
    width = shift.getLeftOperand().getType().getSize() * 8 and
    operation = amount.getUnconverted() and
    amount.getType().getSize() >= operation.getType().getSize() and
    (mask = operation.getLeftOperand().getFullyConverted().getValue().toInt()
     or mask = operation.getRightOperand().getFullyConverted().getValue().toInt()) and
    mask >= 0 and mask < width
  )
}

predicate c1(LShiftExpr shift) {
  shift.getLeftOperand().getUnconverted().(Literal).getValue().toInt() = 1 and // IR C1.literal_operand
  shift.getLeftOperand().getType().getSize() > 0 // IR C1.literal_operand
}

predicate c2(LShiftExpr shift, EqualityOperation check) {
  exists(Expr value, Expr zero |
    (check.getLeftOperand() = value and check.getRightOperand() = zero
     or check.getRightOperand() = value and check.getLeftOperand() = zero) and // IR C2.compare_operands
    zero.getUnconverted().(Literal).getValue().toInt() = 0 and
    DataFlow::localFlow(DataFlow::exprNode(shift), DataFlow::exprNode(value.getUnconverted()))
  )
}

predicate c3(LShiftExpr shift, EqualityOperation check) {
  shift.getEnclosingFunction() = check.getEnclosingFunction() and dominates(shift, check) // IR C3.order
}

predicate c4(LShiftExpr shift) {
  exists(Expr amount, int width |
    amount = shift.getRightOperand().getFullyConverted() and // IR C4.shift_amount
    width = shift.getLeftOperand().getType().getSize() * 8 and // IR C4.width_operand
    exists(lowerBound(amount)) and exists(upperBound(amount)) and
    not safeMask(shift) and
    not (lowerBound(amount) >= 0 and upperBound(amount) < width)
  )
}
predicate matches(LShiftExpr shift, EqualityOperation check) {
  c1(shift) and c2(shift, check) and c3(shift, check) and c4(shift)
}

from LShiftExpr shift, EqualityOperation check
where matches(shift, check)
select shift, check, "source-pattern candidate"
