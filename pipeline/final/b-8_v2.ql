/**
 * Generalized b-8 query (v2): Null pointer check after non-null premise.
 * Derived from compiler-validated specification `specs/structured/b-8_spec_v2.md`.
 */

import cpp
import semmle.code.cpp.controlflow.Dominance
import semmle.code.cpp.controlflow.SSA
import semmle.code.cpp.controlflow.Guards

/** Holds if `e` has pointer type after stripping implicit/explicit conversions. */
predicate isPointerExpr(Expr e) {
  e.getUnconverted().getUnspecifiedType() instanceof PointerType
}

/** Holds if `z` is an integer or pointer zero/NULL constant expression. */
predicate isZeroOrNullConstant(Expr z) {
  z.getValue() = "0"
  or
  z.getUnconverted().(Literal).getValue().toInt() = 0
}

/**
 * Holds if `f` is a standard C library or compiler builtin function whose
 * parameter at `argIdx` carries a nonnull contract (triggering GCC -O2 nonnull inference).
 */
predicate nonnullContractArg(Function f, int argIdx) {
  exists(string name | name = f.getName() |
    name in [
        "memcpy", "__builtin_memcpy", "__memcpy_chk",
        "memmove", "__builtin_memmove", "__memmove_chk",
        "memcmp", "__builtin_memcmp",
        "strcpy", "__builtin_strcpy", "__strcpy_chk",
        "strncpy", "__builtin_strncpy", "__strncpy_chk",
        "strcmp", "__builtin_strcmp",
        "strncmp", "__builtin_strncmp",
        "strcat", "__builtin_strcat", "__strcat_chk",
        "strncat", "__builtin_strncat", "__strncat_chk",
        "strstr", "__builtin_strstr"
      ] and
    argIdx in [0, 1]
    or
    name in [
        "memset", "__builtin_memset", "__memset_chk",
        "memchr", "__builtin_memchr",
        "strlen", "__builtin_strlen",
        "strnlen", "__builtin_strnlen",
        "strchr", "__builtin_strchr",
        "strrchr", "__builtin_strrchr",
        "strdup", "__builtin_strdup",
        "strndup", "__builtin_strndup"
      ] and
    argIdx = 0
  )
  or
  exists(Attribute attr |
    attr = f.getAnAttribute() and
    attr.getName() in ["nonnull", "__nonnull__"] and
    not exists(attr.getAnArgument()) and
    f.getParameter(argIdx).getUnspecifiedType() instanceof PointerType
  )
}

/**
 * Behavioral Slot 1 (`V1..V4` & `NOT E1`):
 * Holds if evaluated operation `preOp` establishes a non-null assumption on `ptrExpr`.
 */
predicate rawNonnullPremise(Expr preOp, Expr ptrExpr) {
  preOp.fromSource() and
  isPointerExpr(ptrExpr) and
  not preOp.isUnevaluated() and
  not exists(AddressOfExpr addr | addr.getOperand().getUnconverted() = preOp) and
  dominates(preOp.getEnclosingFunction().getEntryPoint(), preOp) and
  (
    // V1: Unary pointer dereference (*p read or write)
    ptrExpr = preOp.(PointerDereferenceExpr).getOperand()
    or
    // V2: Subscript access on pointer base (p[i] constant or variable offset)
    ptrExpr = preOp.(ArrayExpr).getArrayBase()
    or
    // V3: Struct/union pointer member access (p->field read or write)
    ptrExpr = preOp.(PointerFieldAccess).getQualifier()
    or
    // V4: Call to standard library / builtin with nonnull parameter contract
    exists(FunctionCall call, int idx |
      preOp = call and
      ptrExpr = call.getArgument(idx) and
      nonnullContractArg(call.getTarget(), idx)
    )
  )
}

/** Holds if `cond` sits directly in a boolean branch/logical test context. */
predicate isDirectBooleanTest(Expr cond) {
  exists(IfStmt s | s.getCondition().getUnconverted() = cond)
  or
  exists(Loop l | l.getCondition().getUnconverted() = cond)
  or
  exists(ConditionalExpr ce | ce.getCondition().getUnconverted() = cond)
  or
  exists(BinaryLogicalOperation log | log.getAnOperand().getUnconverted() = cond)
}

/**
 * Behavioral Slot 3 (`C3_null_check`):
 * Holds if `check` tests whether `ptrExpr` is null, and `nonnullWhenTrue` gives
 * the boolean outcome of `check` under which `ptrExpr` is non-null.
 */
predicate nullCheckWithPolarity(Expr check, Expr ptrExpr, boolean nonnullWhenTrue) {
  check.fromSource() and
  isPointerExpr(ptrExpr) and
  (
    // Explicit == or != against 0 / NULL / (void *)0
    exists(EqualityOperation cmp, Expr zero |
      check = cmp and
      isZeroOrNullConstant(zero) and
      (
        cmp.getLeftOperand() = ptrExpr and cmp.getRightOperand() = zero
        or
        cmp.getRightOperand() = ptrExpr and cmp.getLeftOperand() = zero
      ) and
      (
        cmp instanceof NEExpr and nonnullWhenTrue = true
        or
        cmp instanceof EQExpr and nonnullWhenTrue = false
      )
    )
    or
    // Logical negation (!p)
    check.(NotExpr).getOperand() = ptrExpr and
    nonnullWhenTrue = false
    or
    // Bare pointer condition (if (p), p && extra, p ? a : b, while (p))
    check = ptrExpr.getUnconverted() and
    isDirectBooleanTest(check) and
    nonnullWhenTrue = true
  )
}

/**
 * Direct SSA copy or pointer-cast step `(dDst, vDst) := (T *)vSrc`.
 */
predicate ssaCopyOrCastStep(
  SsaDefinition dDst, StackVariable vDst, SsaDefinition dSrc, StackVariable vSrc
) {
  not dDst.isPhiNode(vDst) and
  not dDst.getDefinition() instanceof AssignOperation and
  not dDst.getDefinition() instanceof CrementOperation and
  vDst.getUnspecifiedType() instanceof PointerType and
  vSrc.getUnspecifiedType() instanceof PointerType and
  exists(Expr rhs |
    rhs = dDst.getDefiningValue(vDst) and
    dSrc.getAUse(vSrc) = rhs.getUnconverted()
  )
}

/**
 * Canonical SSA value origin `(dRoot, vRoot)` for pointer variable use `va`.
 */
predicate exprSsaRoot(Expr e, SsaDefinition dRoot, StackVariable vRoot) {
  exists(SsaDefinition d, StackVariable v |
    d.getAUse(v) = e.getUnconverted() and
    v.getUnspecifiedType() instanceof PointerType and
    ssaDefRoot(d, v, dRoot, vRoot)
  )
}

predicate ssaDefRoot(
  SsaDefinition d, StackVariable v, SsaDefinition dRoot, StackVariable vRoot
) {
  v.getUnspecifiedType() instanceof PointerType and
  d.getAVariable() = v and
  not ssaCopyOrCastStep(dRoot, vRoot, _, _) and
  (
    d = dRoot and v = vRoot
    or
    exists(SsaDefinition dMid, StackVariable vMid |
      ssaCopyOrCastStep(d, v, dMid, vMid) and
      ssaDefRoot(dMid, vMid, dRoot, vRoot)
    )
  )
}

/**
 * Exclusion Slot `E2` (STACK dual-semantics guard):
 * Holds if `preOp` is already protected by an explicit dominating null check on the same SSA root.
 */
predicate hasPriorExplicitNullGuardSsa(Expr preOp, SsaDefinition dRoot, StackVariable vRoot) {
  exists(Expr priorChk, Expr pPrior, boolean nonnullBranch, GuardCondition gc |
    nullCheckWithPolarity(priorChk, pPrior, nonnullBranch) and
    exprSsaRoot(pPrior, dRoot, vRoot) and
    gc = priorChk and
    gc.controls(preOp.getBasicBlock(), nonnullBranch)
  )
}

/** Valid unguarded SSA-backed non-null premise for `(dRoot, vRoot)`. */
predicate validSsaPremise(Expr preOp, SsaDefinition dRoot, StackVariable vRoot) {
  exists(Expr pPre |
    rawNonnullPremise(preOp, pPre) and
    exprSsaRoot(pPre, dRoot, vRoot) and
    not hasPriorExplicitNullGuardSsa(preOp, dRoot, vRoot)
  )
}

/** Relevant `(check, dRoot, vRoot)` candidate triples within the same function. */
predicate candidateSsaCheck(Expr check, SsaDefinition dRoot, StackVariable vRoot) {
  exists(Expr pChk, Expr anyPre |
    nullCheckWithPolarity(check, pChk, _) and
    exprSsaRoot(pChk, dRoot, vRoot) and
    validSsaPremise(anyPre, dRoot, vRoot) and
    anyPre.getEnclosingFunction() = check.getEnclosingFunction()
  )
}

/**
 * Reachability of basic block `bb` from function entry without passing through
 * any basic block containing a `validSsaPremise` for `(dRoot, vRoot)` prior to `check`.
 */
predicate uncoveredAtBlockEntry(
  Expr check, SsaDefinition dRoot, StackVariable vRoot, BasicBlock bb
) {
  candidateSsaCheck(check, dRoot, vRoot) and
  bb = check.getEnclosingFunction().getEntryPoint().getBasicBlock()
  or
  exists(BasicBlock pred |
    uncoveredAtBlockEntry(check, dRoot, vRoot, pred) and
    pred != check.getBasicBlock() and
    not exists(Expr pre |
      validSsaPremise(pre, dRoot, vRoot) and
      pre.getBasicBlock() = pred
    ) and
    bb = pred.getASuccessor()
  )
}

/** Forward basic-block reachability within a function without passing beyond `check`'s block. */
predicate blockReachesCheck(Expr preOp, Expr check, BasicBlock bb) {
  candidateSsaCheck(check, _, _) and
  validSsaPremise(preOp, _, _) and
  preOp.getEnclosingFunction() = check.getEnclosingFunction() and
  bb = preOp.getBasicBlock()
  or
  exists(BasicBlock prev |
    blockReachesCheck(preOp, check, prev) and
    prev != check.getBasicBlock() and
    bb = prev.getASuccessor()
  )
}

/**
 * Holds if `(check, preOp)` matches via an SSA pointer value (covering single dominance
 * and multi-branch all-paths convergence).
 */
predicate matchesSsaCarrier(Expr check, Expr preOp) {
  exists(SsaDefinition dRoot, StackVariable vRoot |
    candidateSsaCheck(check, dRoot, vRoot) and
    validSsaPremise(preOp, dRoot, vRoot) and
    preOp != check and
    (
      strictlyDominates(preOp, check)
      or
      not uncoveredAtBlockEntry(check, dRoot, vRoot, check.getBasicBlock()) and
      preOp.getBasicBlock() != check.getBasicBlock() and
      blockReachesCheck(preOp, check, check.getBasicBlock())
    )
  )
}

/**
 * Same memory-slot carrier (e.g., `h->p` struct field or global/address-taken pointer)
 * where `pPre` and `pChk` read the identical memory location.
 */
predicate sameMemoryCarrier(Expr pPre, Expr pChk) {
  exists(PointerFieldAccess fa1, PointerFieldAccess fa2, SsaDefinition dRoot, StackVariable vRoot |
    fa1 = pPre.getUnconverted() and
    fa2 = pChk.getUnconverted() and
    fa1.getTarget() = fa2.getTarget() and
    exprSsaRoot(fa1.getQualifier(), dRoot, vRoot) and
    exprSsaRoot(fa2.getQualifier(), dRoot, vRoot)
  )
  or
  exists(DotFieldAccess fa1, DotFieldAccess fa2, Variable baseVar |
    fa1 = pPre.getUnconverted() and
    fa2 = pChk.getUnconverted() and
    fa1.getTarget() = fa2.getTarget() and
    fa1.getQualifier().getUnconverted().(VariableAccess).getTarget() = baseVar and
    fa2.getQualifier().getUnconverted().(VariableAccess).getTarget() = baseVar
  )
  or
  exists(Variable v |
    pPre.getUnconverted().(VariableAccess).getTarget() = v and
    pChk.getUnconverted().(VariableAccess).getTarget() = v and
    not exprSsaRoot(pPre, _, _)
  )
}

/** CFG reachability from `preOp` to `mid` without passing `chkOp`, when `strictlyDominates(preOp, chkOp)`. */
predicate cfgStepBetween(Expr preOp, Expr chkOp, ControlFlowNode mid) {
  exists(Expr pPre, Expr pChk |
    rawNonnullPremise(preOp, pPre) and
    nullCheckWithPolarity(chkOp, pChk, _) and
    sameMemoryCarrier(pPre, pChk) and
    strictlyDominates(preOp, chkOp)
  ) and
  mid = preOp.getASuccessor() and
  mid != chkOp
  or
  exists(ControlFlowNode prev |
    cfgStepBetween(preOp, chkOp, prev) and
    mid = prev.getASuccessor() and
    mid != chkOp and
    not strictlyDominates(chkOp, mid)
  )
}

/** Holds if `mid` is a call or write that may clobber an aliased/memory pointer carrier. */
predicate isPotentialMemoryClobber(ControlFlowNode mid) {
  mid instanceof FunctionCall
  or
  mid instanceof Assignment
  or
  mid instanceof CrementOperation
}

/** Holds if `preOp` on a memory carrier is already guarded by a prior explicit null check. */
predicate hasPriorExplicitNullGuardMem(Expr preOp, Expr pPre) {
  exists(Expr priorChk, Expr pPrior, boolean nonnullBranch, GuardCondition gc |
    nullCheckWithPolarity(priorChk, pPrior, nonnullBranch) and
    sameMemoryCarrier(pPrior, pPre) and
    gc = priorChk and
    gc.controls(preOp.getBasicBlock(), nonnullBranch)
  )
}

/**
 * Holds if `(check, preOp)` matches via a clean memory/field carrier with zero intervening clobber.
 */
predicate matchesMemoryCarrier(Expr check, Expr preOp) {
  exists(Expr pPre, Expr pChk |
    rawNonnullPremise(preOp, pPre) and
    nullCheckWithPolarity(check, pChk, _) and
    sameMemoryCarrier(pPre, pChk) and
    preOp != check and
    strictlyDominates(preOp, check) and
    not hasPriorExplicitNullGuardMem(preOp, pPre) and
    not isPotentialMemoryClobber(preOp) and
    not exists(ControlFlowNode mid |
      cfgStepBetween(preOp, check, mid) and
      isPotentialMemoryClobber(mid)
    )
  )
}

from Expr check, Expr deref
where
  matchesSsaCarrier(check, deref)
  or
  matchesMemoryCarrier(check, deref)
select check, deref, "b-8 v2: null check after non-null premise"
