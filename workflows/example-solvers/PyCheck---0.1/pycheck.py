#!/usr/bin/env python3
# ----------------------------------
#
# Module pypcheck.py

"""
Usage: pycheck.py [options] <proof_file>

This program parses (some) TPTP-3 format proofs (FOF only, no frills -
we reuse the PyRes-Parser) and will try to proofcheck the proof, using
E as a backend for deductive steps, and smart hacks for others (I hope
;-)

Options:

 -h
--help
  Print this help.

 -v
--V
  Be a bit more verbose

 -e<path>
--eprover=<path>
  Provide an explixit path to eprover.


Copyright 2026 Stephan Schulz, schulz@eprover.org

This program is free software; you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation; either version 2 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program ; if not, write to the Free Software
Foundation, Inc., 59 Temple Place, Suite 330, Boston,
MA  02111-1307 USA

The original copyright holder can be contacted as

Stephan Schulz
Auf der Altenburg 7
70376 Stuttgart
Germany
Email: schulz@eprover.org

"""

import sys
import asyncio
import re
from resource import RLIMIT_STACK, setrlimit, getrlimit
import getopt
from version import version, Verbose
from derivations import *
from clauses import Clause
from formulas import Formula, WFormula, clauseToFormula
from literals import Literal
from formulacnf import formulaVarNormalize, formulasAreAlphaEquiv
import os
from fofspec import FOFSpec, tptpResolve
from checkutil import VerificationStatus
from terms import termIsVar, termFunc, termArgs
from signature import Signature
from lexer import ScannerError, ParseError

EPROVER = "eprover"

def processOptions(options):
    """
    Process the options given
    """
    global Verbose, EPROVER
    for opt, optarg in options:
        if opt in ("-h", "--help"):
            print("pycheck.py "+version)
            print(__doc__)
            sys.exit()
        elif opt in ("-v", "--Verbose"):
            Verbose = True
        elif opt in ("-e", "--eprover"):
            EPROVER = optarg

res_match_re = re.compile("% SZS status (.*)")

class FileCache:
    """
    Provide access to a set of FOF problems potentially to be read
    from the file names provided.
    """
    def __init__(self, refdir = None):
        self.cache = {}
        self.refdir = refdir
        self.used_files = {}

    def resolve(self, filename):
        """
        Return the real path the file name refers to (resolved like
        the parser does), and remember it as used.
        """
        path = os.path.realpath(tptpResolve(filename, self.refdir))
        self.used_files.setdefault(path, filename)
        return path

    def requestSpec(self, filename):
        """
        Return the FOFSpec corresponding to a given file name."
        """
        if not filename in self.cache:
            spec = FOFSpec()
            spec.parse(filename, self.refdir)
            self.cache[filename] = spec
        return self.cache[filename]

    def getDerivable(self, filename, name):
        """
        Find and return a clause/formula with the given name in the
        spec corresponding to a given file name (or None, if that does
        not exist).
        """
        spec = self.requestSpec(filename)
        return spec.getDerivable(name)

async def run_prover(step, formulas):
    """
    Run E (i.e. EPROVER) and translated the result into a verification
    error (or not).
    """
    job = await asyncio.create_subprocess_shell(
        EPROVER+" --auto-schedule=8 -s --cpu-limit=5 -",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    # print(formulas)
    prob =  "\n".join([repr(f) for f in formulas])+"\n"
    # print("Problem:\n", prob)

    prob = prob.encode('utf-8')
    res_out, res_err = await job.communicate(prob)
    res_out = res_out.decode('utf-8')
    res_err = res_err.decode('utf-8')
    # print(res_out, res_err)
    mo = res_match_re.search(res_out)
    if mo is None:
        VerificationStatus(f"Unknown : E gave no SZS status for '{step.name}'")
    res = mo.groups()[0]
    if res == "ResourceOut":
        VerificationStatus(f"Unknown : Verifying '{step.name}' hit resource limit")
    elif res in ["Satisfiable", "CounterSatisfiable"]:
        VerificationStatus(f"VerifiedBad : '{step.name}' is unsound")
    elif res in ["Theorem", "ContradictoryAxioms"]:
        print(f"% Verified step '{step.name}'")
    else:
        VerificationStatus(f"Unknown : Unexpected resuls {res} for '{step.name}'")


def checkConjectureStructConstraints(step, problem):
    """
    Checks that only plain references of type conjecture and
    negated_conjctures with the appropriate derivation status
    reference a conjecture formula.
    """
    for f in problem.ordered_proof:
        if step in f.getParents():
            if f.type == "conjecture" and f.derivation.isSimpleQuotation():
                continue
            if f.type == "negated_conjecture" and f.derivation.status=="status(cth)":
                continue
            VerificationStatus(f"VerifiedBad : Conjecture '{step.name}' is"
                               +f" used weirdly by {f.name}")


async def checkConjectureQuotation(step, premises, concl):
    """
    Check a derived step with role conjecture. It must quote exactly
    one conjecture C. The rest of the proof establishes the step
    itself (by refuting its negation), so the step must imply C - not
    the other way round. We check this with E, giving the step as an
    axiom and C as the conjecture. (Giving both as conjectures would
    make E prove their disjunction.)
    """
    print(f"# Verifying conjecture step '{step.name}'")
    if len(premises) != 1 or premises[0].type != "conjecture":
        VerificationStatus(f"VerifiedBad : Conjecture step '{step.name}' "
                           +"must quote exactly one conjecture")
    quoted = premises[0]
    if isinstance(quoted, Clause):
        quotedf = clauseToFormula(quoted)
    else:
        quotedf = quoted.formula
    stepf = WFormula(concl, "axiom", "conjecture_step")
    goal = WFormula(quotedf, "conjecture", "prove_to_verify")
    await run_prover(step, [stepf, goal])


def derivableFormula(derivable):
    """
    Return the formula of a WFormula, or the universally closed
    formula corresponding to a Clause.
    """
    if isinstance(derivable, Clause):
        return clauseToFormula(derivable)
    return derivable.formula


def matchTerms(s, t, fwd, bwd):
    """
    Try to extend the variable bijection (fwd: vars of s -> vars of
    t, bwd: its inverse) so that s and t become identical. Return the
    extended maps (as new dicts), or None if this is impossible.
    """
    if termIsVar(s) or termIsVar(t):
        if not (termIsVar(s) and termIsVar(t)):
            return None
        if s in fwd or t in bwd:
            if fwd.get(s) == t and bwd.get(t) == s:
                return fwd, bwd
            return None
        fwd = dict(fwd)
        bwd = dict(bwd)
        fwd[s] = t
        bwd[t] = s
        return fwd, bwd
    if termFunc(s) != termFunc(t) or len(s) != len(t):
        return None
    for sarg, targ in zip(termArgs(s), termArgs(t)):
        res = matchTerms(sarg, targ, fwd, bwd)
        if res is None:
            return None
        fwd, bwd = res
    return fwd, bwd


def matchLiterals(l1, l2, fwd, bwd):
    """
    Generate all extensions of the variable bijection that make l1 and
    l2 identical, treating equations as unordered.
    """
    if l1.isNegative() != l2.isNegative():
        return
    a1 = l1.atom
    a2 = l2.atom
    candidates = [a2]
    if l1.isEquational() and l2.isEquational():
        candidates.append([a2[0], a2[2], a2[1]])
    for cand in candidates:
        res = matchTerms(a1, cand, fwd, bwd)
        if res is not None:
            yield res


def clausesAreVariants(c1, c2):
    """
    Return True if the clauses are equal up to literal order,
    orientation of equations, and a one-to-one renaming of variables
    (each literal of c2 is used exactly once).
    """
    lits1 = c1.literals
    lits2 = c2.literals
    if len(lits1) != len(lits2):
        return False

    def search(i, used, fwd, bwd):
        if i == len(lits1):
            return True
        for j, lit in enumerate(lits2):
            if j in used:
                continue
            for nfwd, nbwd in matchLiterals(lits1[i], lit, fwd, bwd):
                if search(i+1, used | {j}, nfwd, nbwd):
                    return True
        return False

    return search(0, frozenset(), {}, {})


def roleClass(role):
    """
    Map a (parsed) role to the class relevant for input steps:
    conjecture, negated_conjecture, or other (axiom, hypothesis,
    definition, ...). An input step must have the same class as the
    formula it cites, otherwise e.g. the conjecture could be used as
    an axiom.
    """
    if role in ("conjecture", "negated_conjecture"):
        return role
    return "other"


def checkInputStep(step, filecache, proofpath):
    """
    Check a step with justification "file(...)".
    """
    print(f"% Verifying input step '{step.name}'")
    filename, name = step.derivation.parents
    try:
        if filecache.resolve(filename) == proofpath:
            VerificationStatus(f"VerifiedBad : Step '{step.name}' cites the "
                               +"proof file itself as input")
        premise = filecache.getDerivable(filename, name)
    except OSError as err:
        # Missing problem file (or file included from it). This may
        # be a problem of the environment rather than of the proof.
        VerificationStatus(f"Unknown : Cannot read input file for step "
                           +f"'{step.name}': {err.filename or filename}")
    if premise is None:
        VerificationStatus(f"VerifiedBad : Step '{step.name}' is not in the input file")
    if roleClass(step.type) != roleClass(premise.type):
        VerificationStatus(f"VerifiedBad : Step '{step.name}' has role "
                           +f"{step.type}, but cites '{premise.name}' with "
                           +f"role {premise.type}")
    # print(f"Input: {premise}")
    if isinstance(step, Clause) and isinstance(premise, Clause):
        # Provers may reorder literals and turn equations around, so
        # compare clauses up to that (and variable renaming).
        if not clausesAreVariants(step, premise):
            VerificationStatus(f"VerifiedBad : Step '{step.name}' is not a "
                               +f"variant of {premise.name}")
        print(f"% Verified step '{step.name}'")
        return
    stepf = derivableFormula(step)
    premf = derivableFormula(premise)
    if not formulasAreAlphaEquiv(stepf, premf):
        VerificationStatus(f"VerifiedBad : Step '{step.name}' is not alpha-equal to {premise.name}")
    print(f"% Verified step '{step.name}'")


def _boundAbove(form, var):
    """
    Return the set of variables bound by quantifiers in whose scope
    the (unique) quantifier binding var occurs.
    """
    scope = form.findQuantifierScope("?", var)
    if scope is None:
        scope = form.findQuantifierScope("!", var)
    return set(v for (q, v) in scope or ())


def checkSkolemizationStep(step, problem):
    """
    Check a skolemization step by trying to reconstruct it, checking
    for variable skope and symbol freshness.
    """
    print(f"% Verifying Skolemization step '{step.name}'")
    skolem,var,skolemterm,varlist = step.derivation.skolemdata
    if problem.sig.isFun(skolem):
        VerificationStatus(f"VerifiedBad : Skolem symbol '{skolem}' is"
                           +f" not new in '{step.name}'")
    problem.sig.addFun(skolem, len(termArgs(skolemterm)))
    parents = step.getParents()
    if len(parents)!=1:
        VerificationStatus("VerifiedBad : Skolemization step "
                           +f"'{step.name}' has more than one parent")
    parent = parents[0]
    pform = parent.formula
    if not pform.quantifiedVarsAreUnique():
        VerificationStatus("VerifiedBad : Skolemization step "
                           +f"'{step.name}' source '{parent.name}' "
                           +"is not variable-normalized")

    # The variable must be bound by an effectively existential
    # quantifier (? in positive, ! in negative position, not below
    # <=>/<~>). The Skolem term must take as arguments all effectively
    # universal variables in scope that occur in the quantified
    # subformula, and no variables not in scope. Enclosing
    # effectively existential variables need not be arguments.
    scope = pform.findSkolemScope(var)
    if scope is None:
        VerificationStatus("VerifiedBad : Skolemization step "
                           +f"'{step.name}' source '{parent.name}' "
                           +f"does not bind {var}")
    if scope is False:
        VerificationStatus("VerifiedBad : Skolemization step "
                           +f"'{step.name}' source '{parent.name}' "
                           +f"does not bind {var} existentially")
    needed = set(scope) & set(pform.getQuantified(var).collectFreeVars())
    if not needed <= set(varlist):
        VerificationStatus("VerifiedBad : Skolemization step "
                           +f"'{step.name}' does not use all universal "
                           +"variables in scope")
    if not set(varlist) <= _boundAbove(pform, var):
        VerificationStatus("VerifiedBad : Skolemization step "
                           +f"'{step.name}' uses variables not in scope")

    skform = pform.applySkolem(var, skolemterm)
    print("Before:", pform, "Skolemized:", skform, "Step: ", step.formula)
    if not formulasAreAlphaEquiv(step.formula,skform):
        VerificationStatus(f"VerifiedBad : Skolemization of '{step.name}'"
                           +f" does not correspond to '{skform}'")
    print(f"% Verified Skolemization step '{step.name}'")


def checkDefinitionStep(step, problem):
    """
    Check a step with justification introduced(definition,...). We
    accept predicate definitions of the form
       ![X1,...,Xn]: (p(X1,...,Xn) <=> F)
    where p is a new symbol not occurring in F, the Xi are pairwise
    distinct, and F has no free variables other than the Xi. Such a
    definition is a conservative extension, i.e. it preserves
    satisfiability. Other forms are reported as Unknown.
    """
    print(f"% Verifying definition step '{step.name}'")
    if isinstance(step, Clause):
        VerificationStatus(f"Unknown : Cannot handle clausal definition '{step.name}'")
    form = step.formula
    qvars = []
    while form.op == "!":
        qvars.append(form.child1)
        form = form.child2
    if form.op != "<=>" or not form.child1.isLiteral():
        VerificationStatus(f"Unknown : Definition '{step.name}' is not of "
                           +"the form ![X1..Xn]:(p(X1..Xn) <=> F)")
    head = form.child1.child1
    if head.isNegative() or head.isEquational():
        VerificationStatus(f"Unknown : Definition '{step.name}' does not "
                           +"define a predicate symbol")
    pred = termFunc(head.atom)
    args = termArgs(head.atom)
    if not all(termIsVar(a) for a in args) or \
       len(set(args)) != len(args) or \
       len(set(qvars)) != len(qvars) or \
       set(args) != set(qvars):
        VerificationStatus(f"VerifiedBad : Definition '{step.name}': "
                           +"arguments of the defined atom must be exactly "
                           +"the quantified variables")
    body = form.child2
    if not body.collectFreeVars() <= set(args):
        VerificationStatus(f"VerifiedBad : Definition '{step.name}' has "
                           +"free variables not in the defined atom")
    bodysig = Signature()
    body.collectSig(bodysig)
    if bodysig.isPred(pred) or bodysig.isFun(pred):
        VerificationStatus(f"VerifiedBad : Definition '{step.name}' is "
                           +f"circular ('{pred}' occurs in its body)")
    newsyms = step.derivation.newsymbols
    if newsyms and newsyms != [pred]:
        VerificationStatus(f"VerifiedBad : Definition '{step.name}' "
                           +f"defines '{pred}', but announces {newsyms}")
    if problem.sig.isPred(pred) or problem.sig.isFun(pred):
        VerificationStatus(f"VerifiedBad : Defined symbol '{pred}' is "
                           +f"not new in '{step.name}'")
    problem.sig.addPred(pred, len(args))
    print(f"% Verified definition step '{step.name}'")


async def checkProofStep(step, problem, filecache, proofpath):
    """
    Check step (
    """
    print(f"% Performing local checks on '{step.name}'")

    if step.type not in ["axiom",
                         "conjecture",
                         "negated_conjecture",
                         "plain",
                         "definition"]:
        VerificationStatus(f"VerifiedBad : Step '{step.name}' has unknown role {step.type}")
    if step.type == "conjecture":
        checkConjectureStructConstraints(step, problem)

    if not step.derivation:
        VerificationStatus(f"VerifiedBad : Step '{step.name}' has no justification")

    if step.derivation.operator == "file":
        checkInputStep(step, filecache, proofpath)
    elif step.derivation.isDefinition():
        checkDefinitionStep(step, problem)
    else:
        statuses = step.derivation.getDerivationStatuses()
        if len(statuses) > 1:
            VerificationStatus(f"VerifiedBad : Step '{step.name}''s "
                               +f"derivation has multiple statuses: {statuses}")
        premises = step.getParents()
        if isinstance(step, Clause):
            concl = clauseToFormula(step)
        else:
            concl = step.formula
        # print("Premises: ", [p.name for p in premises])
        #for p in premises:
        #    try:
        #        print(p.name, p)
        #    except AssertionError:
        #        print(p.name, p.derivation.parents)
        # print("Conclusion:\n", concl)
        if "status(cth)" in statuses:
            print(f"# Verifying cth step '{step.name}'")
            # new_prem = WFormula(premises[0].formula, "plain", premises[0].name)
            # premises = [new_prem]
            # concl = Formula("~", concl)
            # conclf = WFormula(concl, "conjecture", "prove_to_verify")
            # premises.append(conclf)
            # Negating anything but the conjecture would let a proof
            # refute an axiom with itself.
            if len(premises) != 1 or premises[0].type != "conjecture":
                VerificationStatus(f"VerifiedBad : cth step '{step.name}' "
                                   +"must negate exactly one conjecture")
            lhs  = premises[0].formula
            rhs = Formula("~", concl)
            concl = Formula("<=>", lhs, rhs)
            conclf = WFormula(concl, "conjecture", "prove_to_verify")
            await run_prover(step, [conclf])
        elif "status(thm)" in statuses and step.type == "conjecture":
            await checkConjectureQuotation(step, premises, concl)
        elif "status(thm)" in statuses:
            print(f"# Verifying thm step '{step.name}'")
            conclf = WFormula(concl, "conjecture", "prove_to_verify")
            premises.append(conclf)
            await run_prover(step, premises)
        elif "status(esa)" in statuses:
            print(f"# Verifying esa/skolemize step '{step.name}'")
            if not step.derivation.operator == "skolemize":
                VerificationStatus("Unknown : Cannot handle "
                                   +f"{step.derivation.operator} "
                                   +f"with status(esa) in '{step.name}'")
            checkSkolemizationStep(step, problem)
        elif "status(eqv)" in statuses:
            # The conclusion must be equivalent to the conjunction of
            # the premises.
            print(f"# Verifying eqv step '{step.name}'")
            lhs = Formula("", Literal(["$true"]))
            for p in premises:
                lhs = Formula("&", lhs, derivableFormula(p))
            conclf = WFormula(Formula("<=>", lhs, concl),
                              "conjecture", "prove_to_verify")
            await run_prover(step, [conclf])
        else:
            VerificationStatus(f"Unknown : Cannot check step '{step.name}' "
                               +f"with status {statuses or 'none'}")


async def checkProofSteps(problem, proofpath):
    """
    Go through the (necessary) proof steps and check them. proofpath
    is the real path of the proof file (which must not be cited as
    input).
    """
    filecache = FileCache(problem.refdir)
    for step in problem.ordered_proof:
        await checkProofStep(step, problem, filecache, proofpath)
    if len(filecache.used_files) > 1:
        names = ", ".join(f"'{n}'" for n in filecache.used_files.values())
        print(f"% Warning: proof cites {len(filecache.used_files)} "
              +f"different input files: {names}")




if __name__ == '__main__':
    # We try to increase stack space, since we use a lot of
    # recursion. This works differentially well on different OSes, so
    # it is a bit more complex than I would hope for.
    try:
        soft, hard = getrlimit(RLIMIT_STACK)
        soft = 10*soft
        if  soft > hard > 0:
            soft = hard
        setrlimit(RLIMIT_STACK, (soft, hard))
    except ValueError:
        # For reasons nobody understands, this seems to fail on
        # OS-X. In that case, we just do our best...
        pass

    sys.setrecursionlimit(10000)

    try:
        opts, args = getopt.gnu_getopt(sys.argv[1:],
                                       "hve:",
                                       ["help", "Verbose", "eprover="])
    except getopt.GetoptError as err:
        print(sys.argv[0],":", err)
        sys.exit(1)

    processOptions(opts)

    Derivable.printDerivation = True
    for file in args:
        try:
            proof = FOFSpec()
            try:
                proof.parse(file)
            except (ScannerError, ParseError) as err:
                # The proof itself is syntactically malformed or its
                # annotations are incomplete/inconsistent.
                VerificationStatus(f"VerifiedBad : Malformed proof '{file}': {err}")
            proof.resolveQuasiReferences()
            proof.checkStructure()

            # print(proof)

            asyncio.run(checkProofSteps(proof,
                                        os.path.realpath(tptpResolve(file, None))))
        except Exception as err:
            # Catch-all: never end without an SZS status. SystemExit
            # (from VerificationStatus()) is not an Exception and
            # passes through.
            VerificationStatus(f"Unknown : Internal error "
                               +f"{type(err).__name__}: {err}")

        VerificationStatus(f"VerifiedGood : No problems found with '{file}'")
