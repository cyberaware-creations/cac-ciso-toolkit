#!/usr/bin/env bash
# Rebuilds the short-report example from nothing: a FICTIONAL company, every fact invented.
# "Fernbrook Health Data, Inc. (fictional)" is not a real organisation, and no person named
# here is real — roles stand in for names (BL-257).
#
# Taken from the 2026-12-10 diagnostic dry run, with its BL-295 and BL-297 workarounds
# removed because the engines no longer need them. The stores this writes are committed
# beside it; rerun it only to regenerate them, then re-check the evals.
#
#   bash skills/board-pack/examples/brief/build.sh
set -euo pipefail
E="$(cd "$(dirname "$0")" && pwd)"
T="$(cd "$E/../../.." && pwd)"
DAY=2026-12-10
ME="Fractional CISO (fictional)"
cd "$E"
rm -f context.biz posture.csfp ctx.json vendors.vnd ai.air policies.pol exceptions.exc risks.rr gaps.csv

BC="python3 $T/business-context/scripts/business_context.py"
CSF="python3 $T/nist-csf/scripts/profile_analysis.py"

# ---- Part B answers -> business-context (Part E rows 1-7) ----------------
$BC init context.biz --org "Fernbrook Health Data, Inc. (fictional)" \
  --prepared-by "$ME, fractional CISO" \
  --scope-note "Diagnostic dry run on invented data, 2026-12-10"

$BC set-fact context.biz --segment "Clinic platform subscriptions" --by "CEO (fictional)" --basis "Questionnaire B4"
$BC set-fact context.biz --segment "Analytics add-on" --by "CEO (fictional)" --basis "Questionnaire B4"
$BC set-fact context.biz --goal "SOC 2 Type II report by Q3 2027" --by "CEO (fictional)" --basis "Questionnaire B5"
$BC set-fact context.biz --goal "Close the first health-system contract, which requires a security review" --by "CEO (fictional)" --basis "Questionnaire B5"

$BC set-revenue context.biz --exact 14200000 --currency USD --fiscal-year FY2026 \
  --by "CFO (fictional)" --basis "FY2026 management accounts, unaudited (dry run)"

$BC set-fact context.biz --crown-jewel "Production AWS account" \
  --enables "every clinic's daily schedule and care-gap reports" \
  --at-stake "patient records for every clinic customer, held under their BAAs" \
  --sensitivity "PHI held for customers" --sensitivity-basis "CTO interview, 2026-12-10 (dry run)" \
  --criticality high --criticality-basis "CEO, Questionnaire B6: a day down stops every clinic (dry run)" \
  --depends-on "Okta" --depends-on "GitHub" \
  --by "CEO (fictional)" --basis "Questionnaire B6 and B7"
$BC set-fact context.biz --crown-jewel "GitHub organization" \
  --enables "every product release" \
  --at-stake "all source code and the deploy credentials for production" \
  --by "CTO (fictional)" --basis "CTO interview question 2"

$BC set-fact context.biz --obligation "Clinic BAAs: notify the customer of a breach of their data within 10 days" \
  --by "CEO (fictional)" --basis "Questionnaire B9; template BAA section 4 (invented)"
$BC set-fact context.biz --obligation "Clinic MSA: annual third-party penetration test, report shared on request" \
  --by "CEO (fictional)" --basis "Questionnaire B9"

# Regulatory scope: counsel declares, the questionnaire only gives the lead.
$BC declare context.biz --flag listedEntity --value false \
  --by "Outside counsel (fictional)" --basis "Privately held; venture-backed (dry run)"
$BC declare context.biz --flag secItem105Scope --value false \
  --by "Outside counsel (fictional)" --basis "No registered securities and no reporting obligation (dry run)"
$BC declare context.biz --flag regulatedDataHeld --value true \
  --by "Outside counsel (fictional)" --basis "Holds PHI as a business associate of clinic customers (dry run)"
$BC declare context.biz --flag aiInUse --value true \
  --by "CTO (fictional)" --basis "AI care-summary feature in beta; staff use AI assistants (Questionnaire B18-B19)"
$BC declare context.biz --flag headcountBand --value "51-200" \
  --by "CEO (fictional)" --basis "Questionnaire B2: 92 employees, 14 contractors"
# Board tolerance: Questionnaire B8 said the board has never discussed it. Nothing is recorded.

# ---- Posture: nist-csf (Part E rows 11-13) --------------------------------
$CSF init --name "Fernbrook Health Data (fictional)" --out posture.csfp --owner "$ME"
$CSF quickstart-target posture.csfp --level 2 \
  --rationale "Dry run: a 90-person health-data SaaS preparing for SOC 2"
# AI is declared in use, so apply the Cyber AI Profile overlay; without it the posture engine
# reports an applicability conflict, which the brief would carry.
$CSF overlay enable posture.csfp --focus secure defend --mode advisory

# Log each source the moment it exists. No ratings yet.
$CSF intake add posture.csfp --label "Questionnaire (Part B), CEO" \
  --subjects GV.RM-02 GV.OC-03 --source-date $DAY --recorded-by "$ME"
$CSF intake add posture.csfp --label "IT/MSP interview" \
  --subjects PR.AA-01 PR.AA-03 PR.AA-05 PR.DS-11 ID.AM-01 --source-date $DAY --recorded-by "$ME"
$CSF intake add posture.csfp --label "CTO interview" \
  --subjects PR.PS-06 ID.AM-02 DE.CM-01 --source-date $DAY --recorded-by "$ME"
$CSF intake add posture.csfp --label "Incident readiness interview" \
  --subjects RS.MA-01 RC.RP-01 --source-date $DAY --recorded-by "$ME"
$CSF intake add posture.csfp --label "Evidence C6: six draft policies" \
  --subjects GV.PO-01 --source-date $DAY --recorded-by "$ME"
$CSF intake add posture.csfp --label "Evidence C2/C12: provider and SaaS list" \
  --subjects GV.SC-04 --source-date $DAY --recorded-by "$ME"

$CSF intake list posture.csfp

# ---- Stage 2: registers ----
BC="python3 $T/business-context/scripts/business_context.py"
CSF="python3 $T/nist-csf/scripts/profile_analysis.py"
VND="python3 $T/vendor-register/scripts/vendor_register.py"
AIR="python3 $T/ai-register/scripts/ai_register.py"
POL="python3 $T/policy-register/scripts/policy_register.py"
EXC="python3 $T/exceptions-register/scripts/exceptions_register.py"
RR="python3 $T/risk-register/scripts/score_register.py"

# The applicability payload every register reads through --context
$BC export context.biz --out ctx.json

# ---- Confirm ratings from the queue (0 none, 1 partial, 2 largely, 3 fully) ----
rate() { $CSF set posture.csfp "$1" --current "$2" --source "$3" --confirmed-by "$ME" --rationale "$4"; }
rate GV.RM-02  0 in-0001 "No appetite or tolerance statement exists; the board has never discussed one"
rate GV.OC-03  1 in-0001 "BAA and MSA terms known to the CEO; no register of legal requirements"
rate PR.AA-01  2 in-0002 "Okta for all staff; joiner and leaver steps run by the MSP within a day"
rate PR.AA-03  1 in-0002 "MFA on Okta, but the MSP's shared admin account has none"
rate PR.AA-05  1 in-0002 "Nine people hold AWS admin; no access review has ever run"
rate PR.DS-11  1 in-0002 "Nightly RDS snapshots; a restore has never been tested"
rate ID.AM-01  1 in-0002 "Laptops in MDM; no inventory beyond it"
rate PR.PS-06  2 in-0003 "Branch protection and dependency scanning in CI; no threat modeling"
rate ID.AM-02  1 in-0003 "AWS console only; SaaS sprawl untracked"
rate DE.CM-01  1 in-0003 "CloudTrail on; nobody reviews it"
rate RS.MA-01  1 in-0004 "2024 template plan; never tested; no retainer"
rate RC.RP-01  1 in-0004 "Recovery steps exist only in the CTO's head"
rate GV.PO-01  1 in-0005 "Six policies drafted for SOC 2; none approved"
rate GV.SC-04  0 in-0006 "No supplier inventory or criticality ranking"

# ---- Vendors (Part E row 8) -----------------------------------------------
$VND init vendors.vnd --org "Fernbrook Health Data, Inc. (fictional)" --prepared-by "$ME"
$VND add-vendor vendors.vnd --name "Amazon Web Services" --jurisdiction US --by "$ME"
$VND add-vendor vendors.vnd --name "Bayline IT Services (fictional MSP)" --jurisdiction US-CA --by "$ME"
$VND add-arrangement vendors.vnd --vendor V-001 --services "Production hosting" \
  --supports "Production AWS account" --owner "CTO (fictional)" --by "$ME"
$VND add-arrangement vendors.vnd --vendor V-002 --services "Managed IT and Okta administration" \
  --supports "Production AWS account" --owner "Head of Operations (fictional)" --by "$ME"
$VND set-scale vendors.vnd --levels low,moderate,high
$VND classify vendors.vnd --arrangement VA-001 --context ctx.json \
  --confirm high --by "$ME" --basis "Hosts the crown jewel; no second region"
$VND classify vendors.vnd --arrangement VA-002 --context ctx.json \
  --confirm high --by "$ME" --basis "Holds the shared admin account for Okta"

# ---- AI (Part E rows 9-10) ------------------------------------------------
$AIR init ai.air --org "Fernbrook Health Data, Inc. (fictional)" --prepared-by "$ME"
$AIR intake-discovered ai.air --name "Browser AI assistants used by sales" \
  --source "Questionnaire B18" --found-on $DAY --by "$ME"
$AIR add-system ai.air --name "Care-summary model (fictional)" --provider "Model API provider (fictional)" \
  --version "2026-11 (fictional)" --hosting saas --retrieval-augmented --by "$ME"
# intake-discovered took S-001, so the sanctioned system is S-002
$AIR deploy ai.air --system S-002 --purpose "Drafts visit summaries for clinicians" \
  --owner "CTO (fictional)" --autonomy recommends --data-class "PHI" \
  --supports "Production AWS account" --by "$ME"

# ---- Policies (Part E row 11) ---------------------------------------------
$POL init policies.pol --org "Fernbrook Health Data, Inc. (fictional)" --owner "$ME"
$POL add policies.pol --title "Information Security Policy" --owner "CTO (fictional)" --kind policy --version 0.3 --by "$ME"
$POL add policies.pol --title "Access Control Policy" --owner "CTO (fictional)" --kind policy --version 0.2 --by "$ME"

# ---- Exceptions (Part E row 14): one approved exception ---------------------
$EXC init exceptions.exc --client "Fernbrook Health Data, Inc. (fictional)" --owner "$ME" --actor "$ME"
$EXC except-add exceptions.exc --actor "$ME" --title "MSP shared admin account without MFA" \
  --deviation-from "Access Control Policy draft 0.2: MFA on every account" \
  --compensating "Account restricted to the MSP office IP range" \
  --approver "CEO (fictional)" --justification "MSP tooling cannot use Okta MFA until its Q1 upgrade" \
  --accepted $DAY --revalidation 2027-03-10 --expiry 2027-06-10 --csf PR.AA-03

# ---- Risk register (Part E rows 13 and 15) --------------------------------
$RR init risks.rr --client "Fernbrook Health Data, Inc. (fictional)" --assessor "$ME" \
  --matrix 5 --appetite medium --currency USD \
  --scope-note "Diagnostic dry run, invented data" --why "Engagement start"
$CSF export-gaps posture.csfp --out gaps.csv
$RR import-gaps gaps.csv --into risks.rr --write

# Imported risks are provisional: framework wording, seeded scores, kept off board views.
# Reword and score the ones the report will carry.
rid() { python3 -c "import json,sys; print(next(r['id'] for r in json.load(open('risks.rr'))['risks'] if r.get('csfSubcategoryId')==sys.argv[1]))" "$1"; }
R1=$(rid PR.DS-11); R2=$(rid RS.MA-01); R3=$(rid PR.AA-03)
$RR set-text risks.rr "$R1" --title "Untested backups of the patient data store" \
  --description "If production data is destroyed or encrypted, then clinics lose schedules and care-gap reports for days, and the BAA notice clock starts" \
  --why "Incident readiness interview; PR.DS-11 rated 1"
$RR set-score risks.rr "$R1" --inherent 3 5 --residual 3 5 --owner "CTO (fictional)" --why "No restore ever tested"
$RR set-text risks.rr "$R2" --title "No tested incident response capability" \
  --description "If a breach occurs, then the 10-day customer notice in the BAAs is likely missed" \
  --why "Incident readiness interview; RS.MA-01 rated 1"
$RR set-score risks.rr "$R2" --inherent 3 4 --residual 3 4 --owner "CEO (fictional)" --manager "CTO (fictional)" --why "2024 template plan, never tested, no retainer"
$RR set-text risks.rr "$R3" --title "MSP admin account without MFA" \
  --description "If the MSP's shared admin credential is phished, then an attacker controls Okta and every app behind it" \
  --why "IT/MSP interview; PR.AA-03 rated 1; exception X-001 compensates partly"
$RR set-score risks.rr "$R3" --inherent 4 5 --residual 3 5 --owner "CTO (fictional)" --manager "Bayline IT Services (fictional MSP)" --why "IP restriction lowers likelihood only"

rm -f gaps.csv
# BL-300: the ISO 27001 Statement of Applicability draft from the same Profile. It refuses to
# overwrite, so the old copy goes first; this file is generated, never hand-edited.
rm -f soa-draft.csv
$CSF crosswalk soa posture.csfp --lens iso-27001-2022 --out soa-draft.csv >/dev/null
rm -f iso-clauses.csv
$CSF crosswalk clauses posture.csfp --lens iso-27001-2022 --out iso-clauses.csv \
  --risk risks.rr --policy policies.pol --exceptions exceptions.exc --vendor vendors.vnd \
  --context context.biz >/dev/null
echo "rebuilt the fictional Fernbrook stores in $E"
