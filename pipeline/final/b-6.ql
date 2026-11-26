import cpp
import semmle.code.cpp.controlflow.Dominance

predicate supportedObject(Variable obj) {
  (obj instanceof GlobalOrNamespaceVariable or obj instanceof LocalVariable) and
  exists(obj.getDefinition()) and
  (
    obj.getDefinition().getType().getUnspecifiedType() instanceof IntegralType
    or
    obj.getDefinition().getType().getUnspecifiedType() instanceof PointerType
  )
}

predicate directAddress(Expr e, Variable obj) {
  e.getUnconverted().(AddressOfExpr).getAddressable() = obj
}

predicate stableRelay(LocalVariable relay, AssignExpr write) {
  not relay.isStatic() and
  not relay.isThreadLocal() and
  relay.getUnspecifiedType() instanceof PointerType and
  relay.getFunction() = write.getEnclosingFunction() and
  dominates(relay.getInitializer(), write) and
  not exists(relay.getAnAssignment()) and
  not exists(CrementOperation change |
    change.getOperand().getUnconverted().(VariableAccess).getTarget() = relay
  ) and
  not exists(AddressOfExpr escape | escape.getAddressable() = relay)
}

predicate c1(Variable obj) {
  supportedObject(obj) and
  obj.getDefinition().getType().isConst() // IR C1.qualified_definition
}

predicate c2(Variable obj, AssignExpr write) {
  supportedObject(obj) and
  exists(PointerDereferenceExpr target |
    target = write.getLValue().getUnconverted() and // IR C2.assignment_target
    // Equal extent excludes writing a byte or other smaller subobject view.
    target.getType().getSize() = obj.getDefinition().getType().getSize() and
    (
      directAddress(target.getOperand(), obj) // IR C2.address_operand
      or
      exists(LocalVariable relay |
        target.getOperand().getUnconverted().(VariableAccess).getTarget() = relay and // IR C2.address_operand
        stableRelay(relay, write) and
        directAddress(relay.getInitializer().getExpr(), obj)
      )
    )
  )
}

predicate c3(Variable obj, AssignExpr write) {
  supportedObject(obj) and
  write.fromSource() and
  // R3-v2: a CFG Initializer node does not by itself prove completion.
  // Exclude the whole initializer AST, including init.getExpr() = write.
  not exists(Initializer ownInit |
    ownInit = obj.getInitializer() and
    write = ownInit.getExpr().getAChild*()
  ) and
  dominates(write.getEnclosingFunction().getEntryPoint(), write) and
  (
    exists(StaticStorageDurationVariable staticObj |
      staticObj = obj and
      not staticObj.hasDynamicInitialization()
    )
    or
    exists(LocalVariable localObj |
      localObj = obj and
      strictlyDominates(localObj.getInitializer(), write) // IR C3.initialized_before
    )
  )
}
predicate matches(Variable obj, AssignExpr write) {
  c1(obj) and c2(obj, write) and c3(obj, write)
}

from Variable obj, AssignExpr write
where matches(obj, write)
select write, obj, "Non-initialization indirect write to an object defined with top-level const."
