#!/usr/bin/env python3
"""S8 - Semantic answer cache for the TUF Assist chatbot at the campus edge.

Engineering question
    How many questions should the campus edge server keep in its answer cache, and what
    similarity threshold should it use, so that as many questions as possible are answered
    at the edge while WRONG cached answers stay at or below 1 % of all questions?  And if
    the campus WAN link is down, what share of questions can the edge still answer from
    its (frozen) cache plus a 40-intent offline FAQ pack?

What is real and what is modelled
    * All questions are synthetic: 120 generic helpdesk intents, 8-12 paraphrase templates
      each (English + Roman Urdu style), slot variations, typing noise, plus one-off personal
      questions.  No answer text, dates, amounts or policies of any real university are used.
    * Similarity is computed for real: scikit-learn TF-IDF (word 1-2 grams + char 3-5 grams),
      cosine similarity.  The LRU cache simulation uses the exact similarities (validated
      against scikit-learn and against brute-force lookups inside the script).
    * Lookup latency is measured on a MacBook Air M2 laptop (local).
    * Traffic mix, one-off share, noise rates and outage lengths are modelled assumptions
      (listed in the result JSON under setup.extra_assumptions).

Headline = plain LRU cache (task-literal) on the base traffic.  Two design variants are also
reported with their own full grids: a rule-based personal-details guard and an idealised
admission filter (upper bound); plus plain LRU on FAQ-only traffic.

Run:  cd 04_Simulation && python3 sims/s8_semantic_cache.py
"""
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (DATA, TABLES, PALETTE, rng, load_assumptions, save_result, style, savefig,  # noqa: E402
                    machine_info, Timer)

import bisect  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from collections import OrderedDict  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import scipy.sparse as sp  # noqa: E402
from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402
from sklearn.metrics.pairwise import cosine_similarity  # noqa: E402
from sklearn.preprocessing import normalize  # noqa: E402

KEY = "s8_semantic_cache"
T0 = time.perf_counter()


def log(msg):
    print(f"[{time.perf_counter() - T0:6.1f}s] {msg}", flush=True)


# =============================================================================================
# 1. Design constants (S8-specific assumptions are also written to setup.extra_assumptions)
# =============================================================================================
N_QUESTIONS = 60_000                 # task spec
WARMUP = 10_000                      # first questions only fill the cache; metrics use the rest
CACHE_SIZES = [50, 100, 250, 500, 1000, 2000, 4000]                       # task spec
THRESHOLDS = [0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95]        # task spec (explicit)
SIM_FLOOR = THRESHOLDS[0]
FALSE_HIT_LIMIT = 0.01               # false hits / ALL questions (same base as hit rate)
BASE_ZIPF_S = 1.1                    # task: s ~ 1.0-1.2
BASE_ONE_OFF = 0.25                  # assumption: share of one-off personal / case-specific questions
ONE_OFF_NO_SPECIFICS_SHARE = 0.40    # assumption: one-off questions that contain no digit and no date
ONE_OFF_SPECIFIC_SLOT_P = 0.6        # other one-offs: each optional detail present with p (>= 1 forced)
ONE_OFF_EXTRA_P = 0.45               # optional extra clause on one-off questions
OFFLINE_PACK_SIZE = 40               # task spec
HISTORY_N = 15_000                   # "previous term" log sample: fits IDF + picks the offline pack
ROMAN_URDU_SHARE = 0.30              # assumption: share of questions typed in Roman Urdu style
TEMPLATE_SKEW = 0.6                  # within an intent, phrasing k is used ~ 1/k^0.6 (mild skew)
SLOT_SKEW = 0.7                      # within a slot, synonym k is used ~ 1/k^0.7
NOISE = {"context_prefix": 0.08, "ask_prefix": 0.12, "greeting": 0.10, "suffix": 0.10,
         "chat_speak": 0.08, "typo": 0.15, "second_typo_given_typo": 0.30}
WORD_WEIGHT = 0.5                    # cosine = 0.5 * word-block cosine + 0.5 * char-block cosine
OUTAGE_WINDOWS = 60                  # counterfactual outage windows sampled after warm-up
LAT_QUERIES, LAT_WARM = 1200, 200    # latency benchmark at the recommended size
LAT_QUERIES_SWEEP, LAT_WARM_SWEEP = 350, 50

SCENARIOS = [  # (name, zipf s, one-off share, description) - first one is the base traffic
    ("base", BASE_ZIPF_S, BASE_ONE_OFF, "Base: Zipf s = 1.1, 25 % one-off questions"),
    ("no_one_off", BASE_ZIPF_S, 0.0, "Task-literal: FAQ intents only, no one-off questions"),
    ("one_off_40", BASE_ZIPF_S, 0.40, "More personal questions: 40 % one-off"),
    ("zipf_1.0", 1.0, BASE_ONE_OFF, "Flatter popularity: Zipf s = 1.0"),
    ("zipf_1.2", 1.2, BASE_ONE_OFF, "Steeper popularity: Zipf s = 1.2"),
]
POLICIES = {
    "plain": "Plain LRU (task-literal): every question answered by the cloud is cached",
    "guarded": "Personal-details guard: a question containing a digit or a month name bypasses the cache "
               "(never looked up, never stored) and goes to the cloud / helpdesk",
    "ideal_filter": "Idealised admission filter (upper bound): answers to one-off personal questions are never "
                    "cached (oracle knowledge, not implementable as such)",
}

# =============================================================================================
# 2. Synthetic FAQ space: generic helpdesk intents built from shared phrasing frames
# =============================================================================================
# Answer-invariant slots (synonyms, filler words, Roman Urdu spelling variants). First = most used.
SLOTS = {
    "deadline": ["last date", "deadline", "due date", "final date"],
    "how": ["how can i", "how do i", "how to", "what is the procedure to", "what is the process to"],
    "where": ["where can i", "from where can i", "where do i"],
    "get": ["get", "obtain", "collect"],
    "need": ["need", "want", "have"],
    "pls": ["please", "kindly", "plz"],
    "tell": ["tell me", "let me know", "guide me"],
    "kya": ["kya", "kia"],
    "hai": ["hai", "he", "hy"],
    "hain": ["hain", "hen", "hn"],
    "kab": ["kab", "kb"],
    "kaise": ["kaise", "kese", "kaisay", "kaisy"],
    "kahan": ["kahan", "kahaan", "kaha"],
    "kitni": ["kitni", "kitna", "kitne"],
    "karna": ["karna", "krna"],
    "karein": ["karein", "karen", "krein"],
    "karun": ["karun", "karoon", "krun"],
    "hoga": ["hoga", "ho ga", "hogi"],
    "mujhe": ["mujhe", "mjhe", "mujhay"],
    "chahiye": ["chahiye", "chahye", "chaiye"],
    "milega": ["milay ga", "mile ga", "milega"],
    "batayen": ["batayen", "bataen", "bata dein"],
    "liye": ["liye", "liay", "lye"],
}
FIELD_KEYS = ("obj", "vp", "robj", "rvp", "rbase", "prob", "rprob")

# Phrasing frames shared by all intents of the same question type ("family").  Sharing frames
# across intents is what makes lexical look-alikes (and therefore false hits) realistic.
FRAMES = {
    "deadline": {
        "en": ["what is the {deadline} to {vp}", "when is the {deadline} for {obj}", "{deadline} for {obj}",
               "till what date can i {vp}", "by when do i {need} to {vp}",
               "has the {deadline} for {obj} been announced", "is there still time to {vp}"],
        "ru": ["{rvp} ki {deadline} {kya} {hai}", "{robj} ki akhri tareekh {kya} {hai}",
               "{rvp} ki {deadline} {kab} {hai}", "{robj} ki {deadline} {kab} tak {hai}"]},
    "howto": {
        "en": ["{how} {vp}", "what are the steps to {vp}", "i want to {vp}, what should i do",
               "can you {tell} how to {vp}", "what is the procedure for {obj}", "process for {obj}",
               "i {need} to {vp}, how does it work"],
        "ru": ["{rvp} ka tareeqa {kya} {hai}", "{rvp} ke {liye} {kya} {karna} {hoga}",
               "{robj} ka process {kya} {hai}", "{mujhe} {rvp} ka tareeqa {batayen}"]},
    "where": {
        "en": ["{where} {get} {obj}", "where is {obj} available", "where do i find {obj}",
               "i {need} {obj}, where can i get it", "which office gives {obj}",
               "is {obj} available on the student portal", "where to {get} {obj} from"],
        "ru": ["{robj} {kahan} se {milega}", "{mujhe} {robj} {chahiye}, {kahan} se {milega}",
               "{robj} {kahan} milta {hai}"]},
    "docs": {
        "en": ["what documents are required for {obj}", "which documents do i {need} to {vp}",
               "documents needed for {obj}", "list of documents for {obj}", "what papers should i bring to {vp}",
               "do i need any documents to {vp}", "required documents for {obj}"],
        "ru": ["{rvp} ke {liye} kaun se documents {chahiye}", "{robj} ke {liye} {kya} documents lagte {hain}",
               "{robj} ke documents {kya} {hain}"]},
    "elig": {
        "en": ["who is eligible for {obj}", "am i eligible for {obj}", "what is the eligibility criteria for {obj}",
               "requirements to {vp}", "who can {vp}", "what are the conditions for {obj}", "can i {vp}"],
        "ru": ["{robj} ke {liye} eligibility {kya} {hai}", "{kya} main {robj} ke {liye} eligible hun",
               "{robj} kis ko milta {hai}"]},
    "can": {
        "en": ["can i {vp}", "is it possible to {vp}", "is it allowed to {vp}", "am i allowed to {vp}",
               "is there an option to {vp}", "can students {vp}", "is there any way to {vp}"],
        "ru": ["{kya} main {rbase} sakta hun", "{kya} hum {rbase} sakte {hain}", "{rbase} sakte {hain} {kya}"]},
    "cost": {
        "en": ["how much is the {obj}", "what is the {obj} amount", "{obj} amount", "how much {obj} do i have to pay",
               "what is the current {obj}", "has the {obj} increased this year", "{pls} {tell} the {obj}"],
        "ru": ["{robj} {kitni} {hai}", "{robj} kitne paise {hai}", "{robj} ki amount {kya} {hai}"]},
    "timing": {
        "en": ["what are the timings of the {obj}", "when does the {obj} open", "what time does the {obj} close",
               "{obj} timings", "opening hours of the {obj}", "is the {obj} open on saturday",
               "till what time is the {obj} open"],
        "ru": ["{robj} ki timings {kya} {hain}", "{robj} {kab} khulta {hai}", "{robj} kitne baje band hota {hai}"]},
    "status": {
        "en": ["how can i check the status of my {obj}", "what is the status of my {obj}",
               "where can i track my {obj}", "my {obj} is pending, how do i check it",
               "is there a way to check my {obj} online", "{obj} status", "how will i know about my {obj}"],
        "ru": ["{robj} ka status {kaise} check {karein}", "{mujhe} apni {robj} ka status dekhna {hai}",
               "{robj} ka status {kahan} pata chale ga"]},
    "schedule": {
        "en": ["when is the {obj}", "when will the {obj} be announced", "what is the date of the {obj}",
               "has the {obj} been announced", "{obj} date", "any update about the {obj}", "is the {obj} schedule out"],
        "ru": ["{robj} {kab} {hai}", "{robj} {kab} aye ga", "{robj} ki date {kya} {hai}"]},
    "duration": {
        "en": ["how long does it take to {vp}", "how many days does {obj} take", "how much time does {obj} take",
               "processing time for {obj}", "how soon can i {vp}", "how many working days for {obj}",
               "if i apply today when will i {vp}"],
        "ru": ["{robj} mein kitne din lagte {hain}", "{rvp} mein kitna time lagta {hai}",
               "{robj} kitne dinon mein {milega}"]},
    "problem": {
        "en": ["{prob}, what should i do", "{prob}", "{prob}, please help", "what should i do if {prob}",
               "{prob}, who should i contact", "help, {prob}", "{prob}, how can i fix this"],
        "ru": ["{rprob}, {kya} {karun}", "{rprob}, help {karein}", "{rprob}, ab {kya} {karna} {hoga}"]},
    "contact": {
        "en": ["how can i contact the {obj}", "what is the email of the {obj}", "where is the {obj} office",
               "phone number of the {obj}", "who should i talk to at the {obj}", "{obj} contact details",
               "how do i reach the {obj}"],
        "ru": ["{robj} se rabta {kaise} {karein}", "{robj} ka number {kya} {hai}", "{robj} ka office {kahan} {hai}"]},
    "custom": {"en": [], "ru": []},
}

C_FEE, C_ADM, C_EXAM, C_REG, C_DOC, C_SCH, C_HOS, C_LIB, C_IT, C_STU, C_POL, C_GRAD = (
    "Fees & payments", "Admissions", "Exams & results", "Registration & timetable", "Documents & records",
    "Scholarships & aid", "Hostel & transport", "Library", "IT, LMS & accounts", "Student services",
    "Academic policies", "Graduation")


def _i(cat, key, fam, tier, en=(), ru=(), **fields):
    return {"category": cat, "key": key, "family": fam, "tier": tier, "en": list(en), "ru": list(ru),
            "fields": {k: list(v) for k, v in fields.items()}}


# tier = coarse popularity prior (1 = very common topic, 3 = rare); Zipf ranks follow the tiers.
INTENT_SPECS = [
    # ---------------- Fees & payments (12)
    _i(C_FEE, "fee_deadline", "deadline", 1,
       obj=["the semester fee", "semester fees", "the tuition fee"],
       vp=["pay the semester fee", "submit the semester fee", "deposit my tuition fee"],
       robj=["semester fee", "fee"], rvp=["semester fee jama karwane", "fee submit karne"]),
    _i(C_FEE, "fee_challan", "where", 1, en=["how do i download my fee challan"],
       ru=["fee challan download {kaise} {karun}"],
       obj=["the fee challan", "my fee voucher", "the fee challan form"], robj=["fee challan", "fee voucher"]),
    _i(C_FEE, "fee_installments", "can", 2, en=["is there an installment plan for the semester fee"],
       vp=["pay the fee in installments", "split my semester fee into installments"],
       rbase=["fee installments mein jama kar", "fee qiston mein de"]),
    _i(C_FEE, "late_fee_fine", "cost", 2, en=["what happens if i pay the fee after the due date"],
       obj=["late fee fine", "late payment fine", "late fee charge"], robj=["late fee fine", "late fee ka jurmana"]),
    _i(C_FEE, "fee_refund", "howto", 3,
       vp=["get a fee refund", "apply for a refund of my fee"], obj=["fee refund", "a fee refund"],
       robj=["fee refund", "fee wapsi"], rvp=["fee refund lene", "fee wapas lene"]),
    _i(C_FEE, "online_fee_payment", "howto", 1,
       vp=["pay the fee online", "pay my fee through mobile banking"],
       obj=["online fee payment", "paying the fee online"],
       robj=["online fee payment", "fee online"], rvp=["fee online jama karwane", "mobile app se fee pay karne"]),
    _i(C_FEE, "fee_structure", "where", 2,
       obj=["the fee structure", "the program fee schedule", "fee details for my program"],
       robj=["fee structure", "program ki fee details"]),
    _i(C_FEE, "fee_not_updated", "problem", 2,
       prob=["i paid my fee but the portal still shows it unpaid", "my fee payment is not updated on the portal",
             "i paid the fee but my status still shows pending"],
       rprob=["fee jama karwa di hai lekin portal par unpaid show ho rahi hai",
              "fee pay ki thi magar portal par update nahi hui"]),
    _i(C_FEE, "sibling_discount", "elig", 3,
       obj=["the sibling discount", "a sibling fee concession"],
       vp=["get a sibling discount on my fee", "apply for the sibling concession"],
       robj=["sibling discount", "behan bhai wala discount"]),
    _i(C_FEE, "fee_banks", "custom", 3,
       en=["which banks accept the university fee", "can i pay the fee at any bank branch",
           "list of banks for fee payment", "where can i pay my fee in cash", "is the fee accepted at all bank branches",
           "which bank branch should i go to for the fee", "can i pay the fee at a nearby bank"],
       ru=["fee kis bank mein jama hoti {hai}", "{kya} kisi bhi bank mein fee jama ho sakti {hai}",
           "fee jama karwane ke {liye} kaun sa bank {hai}"]),
    _i(C_FEE, "fee_receipt", "where", 3,
       obj=["my fee receipt", "the paid fee receipt", "a payment receipt for my fee"],
       robj=["fee receipt", "fee ki raseed"]),
    _i(C_FEE, "dues_block", "problem", 3,
       prob=["my portal is blocked because of unpaid dues", "i cannot see my result because of pending dues",
             "my account shows outstanding dues"],
       rprob=["dues ki wajah se portal block ho gaya hai", "pending dues ki wajah se result nahi dikh raha"]),
    # ---------------- Admissions (10)
    _i(C_ADM, "admission_deadline", "deadline", 1,
       obj=["admissions", "the admission form", "admission applications"],
       vp=["apply for admission", "submit the admission form"],
       robj=["admission", "admission form"], rvp=["admission apply karne", "admission form jama karwane"]),
    _i(C_ADM, "admission_howto", "howto", 1,
       vp=["apply for admission", "apply online for admission", "get admission in a bs program"],
       obj=["admission", "the online admission application"],
       robj=["admission", "online admission"], rvp=["admission lene", "online apply karne"]),
    _i(C_ADM, "admission_eligibility", "elig", 2,
       obj=["admission in bs programs", "undergraduate admission", "admission"],
       vp=["apply for a bs program with intermediate marks", "get admission after a levels"],
       robj=["bs admission", "admission"]),
    _i(C_ADM, "entry_test", "schedule", 1,
       obj=["entry test", "admission test", "university entry test"], robj=["entry test", "admission test"]),
    _i(C_ADM, "merit_list", "schedule", 1,
       obj=["merit list", "first merit list", "admission merit list"], robj=["merit list", "pehli merit list"]),
    _i(C_ADM, "admission_documents", "docs", 2,
       obj=["admission", "the admission application"], vp=["apply for admission", "complete my admission"],
       robj=["admission"], rvp=["admission lene", "admission confirm karne"]),
    _i(C_ADM, "programs_offered", "custom", 2,
       en=["which programs are offered", "what degree programs does the university offer", "list of bs programs",
           "do you offer bs artificial intelligence", "which ms programs are available",
           "programs offered in the evening", "is there a bba program", "what subjects can i study here"],
       ru=["university mein kaun se programs {hain}", "{kya} yahan bs ai {hai}",
           "kaun kaun se degree programs offer hote {hain}"]),
    _i(C_ADM, "credit_transfer", "can", 3,
       vp=["transfer my credits from another university", "transfer from another university",
           "get credit for courses taken elsewhere"],
       rbase=["dusri university se credits transfer kar", "credit hours transfer karwa"]),
    _i(C_ADM, "admission_fee", "cost", 2,
       obj=["admission fee", "admission processing fee", "application fee"], robj=["admission fee", "application fee"]),
    _i(C_ADM, "admission_status", "status", 2,
       obj=["admission application", "admission status"], robj=["admission application", "admission"]),
    # ---------------- Exams & results (12)
    _i(C_EXAM, "final_exam_schedule", "schedule", 1,
       obj=["final exam date sheet", "final exam schedule", "datesheet of finals"],
       robj=["final exam datesheet", "finals ki datesheet"]),
    _i(C_EXAM, "midterm_schedule", "schedule", 1,
       obj=["midterm schedule", "mid term date sheet", "midterm exams"], robj=["midterm datesheet", "mids"]),
    _i(C_EXAM, "result_announcement", "schedule", 1,
       obj=["semester result", "final result", "result of this semester"], robj=["result", "semester ka result"]),
    _i(C_EXAM, "result_check", "howto", 1,
       vp=["check my result", "see my semester result online", "view my grades"],
       obj=["result checking", "checking grades online"],
       robj=["result", "grades"], rvp=["result check karne", "grades dekhne"]),
    _i(C_EXAM, "rechecking", "howto", 2,
       vp=["apply for rechecking of my paper", "request paper rechecking", "get my exam paper rechecked"],
       obj=["paper rechecking", "rechecking"], robj=["paper rechecking", "rechecking"],
       rvp=["paper recheck karwane", "rechecking apply karne"]),
    _i(C_EXAM, "supplementary_exam", "elig", 2,
       obj=["the supplementary exam", "supply exam", "special exam"],
       vp=["sit the supplementary exam", "appear in the supply exam"],
       robj=["supplementary exam", "supply exam"]),
    _i(C_EXAM, "exam_fee", "cost", 3,
       obj=["exam fee", "examination fee", "supplementary exam fee"], robj=["exam fee", "supply exam ki fee"]),
    _i(C_EXAM, "admit_card", "where", 1,
       obj=["my admit card", "the roll number slip", "exam entry slip"], robj=["admit card", "roll number slip"]),
    _i(C_EXAM, "missed_exam", "problem", 2,
       prob=["i missed my final exam because i was sick", "i could not attend my exam due to illness",
             "i missed a paper because of an emergency"],
       rprob=["main bimar tha is liye paper miss ho gaya", "emergency ki wajah se exam nahi de saka"]),
    _i(C_EXAM, "exam_hall_rules", "custom", 3,
       en=["what items are allowed in the exam hall", "can i take my phone into the exam",
           "are calculators allowed in exams", "exam hall rules", "is a scientific calculator allowed",
           "what should i bring to the exam", "can i wear a smart watch in the exam", "dress code for exams"],
       ru=["exam hall mein {kya} le ja sakte {hain}", "{kya} paper mein calculator allowed {hai}",
           "exam mein mobile le ja sakte {hain} {kya}"]),
    _i(C_EXAM, "grade_improvement", "can", 2,
       vp=["improve my grade by repeating a course", "retake a course to improve my gpa", "improve a c grade"],
       rbase=["grade improve kar", "course dobara le kar gpa behtar kar"]),
    _i(C_EXAM, "gpa_calculation", "custom", 2,
       en=["how is gpa calculated", "how is cgpa calculated", "what is the grading scale",
           "how many points is a b plus", "gpa calculation method", "how are grades converted to gpa",
           "what is the passing grade", "explain the grading policy"],
       ru=["gpa {kaise} calculate hota {hai}", "cgpa {kaise} banta {hai}", "grading system {kya} {hai}"]),
    # ---------------- Registration & timetable (10)
    _i(C_REG, "course_registration", "howto", 1,
       vp=["register for courses", "enroll in courses for next semester", "register my courses online"],
       obj=["course registration", "online course enrollment"],
       robj=["course registration", "courses ki registration"], rvp=["courses register karne", "course enroll karne"]),
    _i(C_REG, "registration_deadline", "deadline", 1,
       obj=["course registration", "course enrollment"], vp=["register for courses", "enroll in courses"],
       robj=["course registration", "registration"], rvp=["courses register karne", "registration karwane"]),
    _i(C_REG, "add_drop", "howto", 2,
       vp=["add or drop a course", "drop a course after registration", "add a new course to my registration"],
       obj=["add drop", "the add drop period"],
       robj=["add drop", "course drop"], rvp=["course add ya drop karne", "course drop karne"]),
    _i(C_REG, "timetable", "where", 1,
       obj=["the class timetable", "my timetable", "class schedule for this semester"],
       robj=["timetable", "class schedule"]),
    _i(C_REG, "course_withdrawal", "howto", 3,
       vp=["withdraw from a course", "get a w grade in a course"], obj=["course withdrawal", "withdrawing from a course"],
       robj=["course withdrawal", "course withdraw"], rvp=["course withdraw karne"]),
    _i(C_REG, "semester_freeze", "howto", 2,
       vp=["freeze my semester", "take a semester break", "defer my studies for one semester"],
       obj=["semester freeze", "semester deferment"], robj=["semester freeze"],
       rvp=["semester freeze karwane", "semester break lene"]),
    _i(C_REG, "credit_hour_limit", "custom", 3,
       en=["how many credit hours can i take in a semester", "maximum credit hours per semester",
           "can i take more than 18 credit hours", "credit hour limit", "minimum credit hours for a regular student",
           "can i register 21 credit hours", "is there a cap on credit hours", "how many courses can i take"],
       ru=["{kitni} credit hours le sakte {hain}", "ek semester mein {kitni} courses le sakte {hain}",
           "maximum credit hours {kya} {hain}"]),
    _i(C_REG, "section_change", "can", 2,
       vp=["change my section", "switch to another section", "move to the morning section"],
       rbase=["section change kar", "dusre section mein shift ho"]),
    _i(C_REG, "summer_semester", "schedule", 2,
       obj=["summer semester", "summer session", "summer classes"], robj=["summer semester", "summer classes"]),
    _i(C_REG, "classes_start", "schedule", 1,
       en=["when will classes start", "when do classes begin this semester"], ru=["classes {kab} start hon gi"],
       obj=["start of classes", "first day of classes", "new semester"], robj=["classes", "naya semester"]),
    # ---------------- Documents & records (12)
    _i(C_DOC, "transcript_request", "howto", 1,
       vp=["request an official transcript", "apply for my transcript", "get my transcript"],
       obj=["transcript request", "an official transcript"],
       robj=["transcript"], rvp=["transcript apply karne", "transcript banwane"]),
    _i(C_DOC, "transcript_fee", "cost", 2,
       obj=["transcript fee", "transcript charges", "fee for an official transcript"],
       robj=["transcript fee", "transcript ki fee"]),
    _i(C_DOC, "transcript_time", "duration", 2,
       vp=["get my transcript", "receive an official transcript"], obj=["a transcript", "transcript processing"],
       robj=["transcript"], rvp=["transcript milne", "transcript banne"]),
    _i(C_DOC, "degree_issuance", "howto", 2,
       vp=["get my original degree", "collect my degree", "apply for my degree"],
       obj=["degree issuance", "original degree collection"],
       robj=["degree", "original degree"], rvp=["degree lene", "degree collect karne"]),
    _i(C_DOC, "degree_verification", "howto", 3,
       vp=["get my degree verified", "verify my degree for a job", "get degree verification for going abroad"],
       obj=["degree verification", "verification of my degree"],
       robj=["degree verification"], rvp=["degree verify karwane"]),
    _i(C_DOC, "character_certificate", "where", 2,
       obj=["a character certificate", "my character certificate", "a conduct certificate"],
       robj=["character certificate"]),
    _i(C_DOC, "enrollment_letter", "where", 2,
       obj=["an enrollment certificate", "a bonafide certificate", "a student status letter"],
       robj=["enrollment certificate", "bonafide certificate"]),
    _i(C_DOC, "migration_certificate", "howto", 3,
       vp=["get a migration certificate", "get an noc for migration"],
       obj=["migration certificate", "migration noc"], robj=["migration certificate"],
       rvp=["migration certificate lene"]),
    _i(C_DOC, "name_correction", "howto", 3,
       vp=["correct my name in university records", "fix a spelling mistake in my name",
           "change my father name spelling on records"],
       obj=["name correction", "record correction"], robj=["naam ki correction"],
       rvp=["naam theek karwane", "record mein naam correct karwane"]),
    _i(C_DOC, "lost_id_card", "problem", 2,
       prob=["i lost my student card", "my university id card is lost", "i lost my student id"],
       rprob=["mera student card gum ho gaya hai", "university card kho gaya hai"]),
    _i(C_DOC, "provisional_certificate", "where", 3,
       obj=["the provisional certificate", "a provisional degree certificate"], robj=["provisional certificate"]),
    _i(C_DOC, "document_attestation", "howto", 3,
       vp=["get my documents attested", "get attested copies of my transcript"],
       obj=["document attestation", "attestation of documents"],
       robj=["documents attestation"], rvp=["documents attest karwane"]),
    # ---------------- Scholarships & aid (10)
    _i(C_SCH, "need_based_scholarship", "howto", 1,
       vp=["apply for a need based scholarship", "apply for financial aid"],
       obj=["need based scholarship", "financial aid"],
       robj=["need based scholarship", "financial aid"],
       rvp=["need based scholarship apply karne", "financial aid lene"]),
    _i(C_SCH, "merit_scholarship", "elig", 2,
       obj=["the merit scholarship", "merit based scholarship"],
       vp=["get the merit scholarship", "qualify for a merit scholarship"], robj=["merit scholarship"]),
    _i(C_SCH, "scholarship_deadline", "deadline", 2,
       obj=["scholarship applications", "the scholarship form"],
       vp=["apply for a scholarship", "submit the scholarship form"],
       robj=["scholarship form", "scholarship"], rvp=["scholarship apply karne", "scholarship form jama karwane"]),
    _i(C_SCH, "scholarship_documents", "docs", 2,
       obj=["a scholarship application", "the need based scholarship"],
       vp=["apply for a scholarship", "complete my scholarship form"],
       robj=["scholarship"], rvp=["scholarship apply karne"]),
    _i(C_SCH, "scholarship_status", "status", 2,
       obj=["scholarship application", "scholarship result"], robj=["scholarship application", "scholarship"]),
    _i(C_SCH, "scholarship_disbursement", "schedule", 2,
       obj=["scholarship payment", "scholarship disbursement", "scholarship amount transfer"],
       robj=["scholarship ki payment", "scholarship ke paise"]),
    _i(C_SCH, "external_scholarships", "custom", 3,
       en=["are there any external scholarships", "government scholarships for students",
           "scholarships from outside organizations", "where can i find external funding",
           "are there scholarships for postgraduate students", "any scholarship for students from other provinces",
           "list of available scholarships", "which scholarships can i apply for"],
       ru=["bahar ke scholarships kaun se {hain}", "{kya} koi government scholarship {hai}",
           "kaun kaun si scholarships available {hain}"]),
    _i(C_SCH, "fee_waiver", "elig", 3,
       obj=["a fee waiver", "fee concession", "fee reduction"], vp=["get a fee waiver", "request a fee concession"],
       robj=["fee waiver", "fee concession"]),
    _i(C_SCH, "scholarship_renewal", "howto", 3,
       vp=["renew my scholarship", "continue my scholarship next year"],
       obj=["scholarship renewal", "renewing my scholarship"], robj=["scholarship renewal"],
       rvp=["scholarship renew karwane"]),
    _i(C_SCH, "student_loan", "elig", 3,
       obj=["an interest free loan", "a student loan", "qarz e hasna"],
       vp=["get an interest free loan", "apply for a student loan"], robj=["student loan", "interest free loan"]),
    # ---------------- Hostel & transport (12)
    _i(C_HOS, "hostel_apply", "howto", 1,
       vp=["apply for a hostel room", "get a room in the hostel", "apply for hostel accommodation"],
       obj=["hostel admission", "hostel accommodation"],
       robj=["hostel", "hostel room"], rvp=["hostel apply karne", "hostel mein room lene"]),
    _i(C_HOS, "hostel_fee", "cost", 1,
       obj=["hostel fee", "hostel charges", "hostel rent"], robj=["hostel fee", "hostel ka kiraya"]),
    _i(C_HOS, "hostel_availability", "custom", 2,
       en=["are hostel seats available", "is there any vacancy in the hostel", "hostel seats available for girls",
           "is there space in the boys hostel", "are rooms available in the hostel this semester", "hostel vacancy",
           "can i still get a hostel seat", "are hostel rooms full"],
       ru=["hostel mein seat {hai} {kya}", "{kya} hostel mein jagah {hai}", "girls hostel mein room mil sakta {hai}"]),
    _i(C_HOS, "hostel_timings", "timing", 2, en=["what is the hostel curfew time"],
       obj=["hostel gate", "hostel entry", "hostel"], robj=["hostel gate", "hostel"]),
    _i(C_HOS, "mess_charges", "cost", 2,
       obj=["mess charges", "mess fee", "monthly mess bill"], robj=["mess charges", "mess ka bill"]),
    _i(C_HOS, "hostel_room_change", "can", 3,
       vp=["change my hostel room", "shift to another room in the hostel", "change my roommate"],
       rbase=["hostel room change kar", "dusre room mein shift ho"]),
    _i(C_HOS, "hostel_leave", "howto", 3,
       vp=["get weekend leave from the hostel", "apply for leave from the hostel"],
       obj=["hostel leave", "weekend leave"], robj=["hostel leave", "weekend leave"],
       rvp=["hostel se chutti lene", "weekend leave lene"]),
    _i(C_HOS, "transport_routes", "where", 1,
       obj=["the bus routes", "university transport routes", "the point routes"], robj=["bus routes", "point routes"]),
    _i(C_HOS, "transport_fee", "cost", 2,
       obj=["transport fee", "bus fee", "point charges"], robj=["transport fee", "bus ki fee"]),
    _i(C_HOS, "transport_registration", "howto", 2,
       vp=["register for university transport", "get a transport card", "apply for the university bus"],
       obj=["transport registration", "bus card"], robj=["transport", "bus card"],
       rvp=["transport register karne", "bus card banwane"]),
    _i(C_HOS, "bus_timings", "custom", 1,
       en=["what are the bus timings", "when does the university bus leave", "bus departure time after classes",
           "what time does the first point arrive", "point timings for evening classes",
           "when do buses leave the campus", "bus schedule", "what time is the last bus"],
       ru=["bus {kab} chalti {hai}", "point ki timings {kya} {hain}", "aakhri bus {kitni} baje {hai}"]),
    _i(C_HOS, "parking", "howto", 3,
       vp=["get a parking sticker", "get a parking permit", "register my bike for parking"],
       obj=["parking sticker", "parking permit"], robj=["parking sticker"], rvp=["parking sticker banwane"]),
    # ---------------- Library (10)
    _i(C_LIB, "library_hours", "timing", 1,
       obj=["library", "central library", "university library"], robj=["library"]),
    _i(C_LIB, "book_issue", "howto", 2,
       vp=["borrow a book", "issue a book from the library", "check out a library book"],
       obj=["book issuing", "borrowing books"], robj=["library book", "book issue"],
       rvp=["library se book issue karwane", "book lene"]),
    _i(C_LIB, "book_limit", "custom", 3,
       en=["how many books can i borrow", "maximum books i can issue", "book borrowing limit",
           "how many books at one time", "for how many days can i keep a book", "loan period for library books",
           "can i issue more than three books", "library borrowing rules"],
       ru=["{kitni} books issue ho sakti {hain}", "book {kitni} din rakh sakte {hain}",
           "library se {kitni} kitaben le sakte {hain}"]),
    _i(C_LIB, "book_renewal", "howto", 3,
       vp=["renew a library book", "extend the due date of my book", "renew my issued book online"],
       obj=["book renewal", "renewing a book"], robj=["book renewal", "book renew"], rvp=["book renew karwane"]),
    _i(C_LIB, "library_fine", "cost", 3,
       obj=["library fine", "late return fine", "overdue book fine"], robj=["library fine", "library ka jurmana"]),
    _i(C_LIB, "lost_library_book", "problem", 3,
       prob=["i lost a library book", "i lost the book i borrowed from the library",
             "a library book i issued is damaged"],
       rprob=["library ki book gum ho gayi hai", "issue ki hui kitab kho gayi"]),
    _i(C_LIB, "digital_library", "howto", 2,
       vp=["access the digital library", "access online journals from home",
           "download research papers through the library"],
       obj=["digital library access", "e library"], robj=["digital library", "e library"],
       rvp=["digital library use karne", "online journals access karne"]),
    _i(C_LIB, "library_card", "howto", 3,
       vp=["get a library card", "become a library member", "activate my library membership"],
       obj=["library card", "library membership"], robj=["library card"], rvp=["library card banwane"]),
    _i(C_LIB, "past_papers", "where", 1,
       obj=["past papers", "previous exam papers", "old question papers"], robj=["past papers", "purane papers"]),
    _i(C_LIB, "study_room_booking", "howto", 3,
       vp=["book a group study room", "reserve a discussion room in the library"],
       obj=["study room booking", "discussion room booking"], robj=["study room"], rvp=["study room book karne"]),
    # ---------------- IT, LMS & accounts (12)
    _i(C_IT, "lms_password_reset", "howto", 1,
       vp=["reset my lms password", "recover my lms account", "change my lms password"],
       obj=["lms password reset", "lms password recovery"], robj=["lms password"],
       rvp=["lms password reset karne", "lms ka password change karne"]),
    _i(C_IT, "portal_password_reset", "howto", 1,
       vp=["reset my student portal password", "recover my portal account", "change my portal password"],
       obj=["portal password reset", "student portal password recovery"], robj=["portal password"],
       rvp=["portal password reset karne", "portal ka password change karne"]),
    _i(C_IT, "university_email", "howto", 2,
       vp=["get my university email", "activate my student email account", "log in to my student email"],
       obj=["student email account", "university email activation"],
       robj=["university email", "student email"], rvp=["university email banwane", "email activate karne"]),
    _i(C_IT, "wifi_access", "howto", 1,
       vp=["connect to campus wifi", "get the wifi password", "register my phone on the campus wifi"],
       obj=["wifi access", "campus wifi"], robj=["wifi", "campus wifi"],
       rvp=["wifi connect karne", "wifi ka password lene"]),
    _i(C_IT, "lms_assignment_upload", "howto", 1,
       vp=["upload my assignment on lms", "submit an assignment on the lms", "resubmit my assignment on lms"],
       obj=["assignment submission on lms", "lms assignment upload"], robj=["assignment", "lms assignment"],
       rvp=["lms par assignment upload karne", "assignment submit karne"]),
    _i(C_IT, "lms_courses_missing", "problem", 2,
       prob=["my courses are not showing on lms", "a registered course is missing from my lms",
             "lms is not showing my new courses"],
       rprob=["lms par mere courses show nahi ho rahe", "lms mein course nazar nahi aa raha"]),
    _i(C_IT, "software_licenses", "where", 3,
       obj=["free software licenses", "the student office software license", "licensed software for students"],
       robj=["software license", "free software"]),
    _i(C_IT, "computer_labs", "timing", 2,
       obj=["computer labs", "it labs", "computer lab"], robj=["computer lab", "lab"]),
    _i(C_IT, "it_helpdesk", "contact", 2,
       obj=["it helpdesk", "it support team", "it department"], robj=["it helpdesk", "it department"]),
    _i(C_IT, "portal_login_problem", "problem", 1,
       prob=["i cannot log in to the student portal", "the portal says invalid credentials",
             "my portal login is not working"],
       rprob=["portal par login nahi ho raha", "portal invalid password bata raha hai"]),
    _i(C_IT, "online_class_link", "where", 2,
       obj=["the online class link", "the virtual class link", "the link for online lectures"],
       robj=["online class ka link", "class link"]),
    _i(C_IT, "account_locked", "problem", 3,
       prob=["my account got locked after wrong password attempts", "my lms account is locked",
             "my account is blocked after too many attempts"],
       rprob=["galat password ki wajah se account lock ho gaya", "mera account block ho gaya hai"]),
    # ---------------- Student services (10)
    _i(C_STU, "counselling", "howto", 2,
       vp=["book a counselling session", "talk to the student counsellor", "get an appointment with the counsellor"],
       obj=["counselling services", "student counselling"], robj=["counselling", "counsellor"],
       rvp=["counsellor se milne", "counselling session book karne"]),
    _i(C_STU, "medical_centre", "timing", 2,
       obj=["medical centre", "university clinic", "campus dispensary"], robj=["medical centre", "dispensary"]),
    _i(C_STU, "sports_facilities", "timing", 3,
       obj=["sports complex", "gym", "swimming pool"], robj=["gym", "sports complex"]),
    _i(C_STU, "join_society", "howto", 2,
       vp=["join a student society", "become a member of a club", "start a new student society"],
       obj=["society membership", "student clubs"], robj=["society", "club"],
       rvp=["society join karne", "club ka member banne"]),
    _i(C_STU, "internship_help", "howto", 2,
       vp=["find an internship", "get an internship letter from the university",
           "apply for internships through the university"],
       obj=["internship placement", "internship letter"], robj=["internship"],
       rvp=["internship dhoondne", "internship letter lene"]),
    _i(C_STU, "job_fair", "schedule", 3,
       obj=["job fair", "career fair", "career expo"], robj=["job fair", "career fair"]),
    _i(C_STU, "lost_and_found", "where", 3,
       obj=["the lost and found", "my lost belongings", "lost items on campus"],
       robj=["lost and found", "gumshuda saman"]),
    _i(C_STU, "cafeteria_timings", "timing", 2,
       obj=["cafeteria", "canteen", "food court"], robj=["cafeteria", "canteen"]),
    _i(C_STU, "complaint", "howto", 3,
       vp=["file a complaint", "submit a complaint about a staff member", "report a problem anonymously"],
       obj=["complaint process", "student complaints"], robj=["complaint", "shikayat"],
       rvp=["complaint karne", "shikayat darj karwane"]),
    _i(C_STU, "orientation", "schedule", 2,
       obj=["orientation", "orientation day for new students", "freshers orientation"],
       robj=["orientation", "orientation day"]),
    # ---------------- Academic policies (6)
    _i(C_POL, "attendance_requirement", "custom", 1,
       en=["what is the minimum attendance required", "attendance policy", "how much attendance is compulsory",
           "minimum attendance to sit the final exam", "what percentage of attendance is required",
           "is 75 percent attendance compulsory", "attendance rules for students", "how many classes can i miss"],
       ru=["{kitni} attendance zaroori {hai}", "attendance policy {kya} {hai}",
           "{kitni} classes miss kar sakte {hain}"]),
    _i(C_POL, "short_attendance", "problem", 2, en=["can i sit the final exam with short attendance"],
       prob=["my attendance is short", "i have short attendance in one course", "my attendance is below the limit"],
       rprob=["meri attendance short hai", "attendance kam hai, paper de sakta hun"]),
    _i(C_POL, "plagiarism_policy", "custom", 3,
       en=["what is the plagiarism policy", "what similarity index is allowed",
           "how much plagiarism is acceptable in a thesis", "plagiarism limit for assignments",
           "how do i check my thesis for plagiarism", "what happens if plagiarism is found",
           "similarity report for thesis", "acceptable similarity percentage"],
       ru=["plagiarism {kitni} allowed {hai}", "thesis ka similarity index {kya} hona chahiye",
           "plagiarism check {kaise} hota {hai}"]),
    _i(C_POL, "academic_probation", "custom", 3,
       en=["what happens if my cgpa falls below the minimum", "what is academic probation",
           "how to get off probation", "minimum cgpa to continue studies", "will i be dropped if my gpa is low",
           "probation rules", "what if my cgpa is below 2", "can i be expelled for low cgpa"],
       ru=["cgpa kam ho jaye to {kya} hota {hai}", "probation {kya} hoti {hai}",
           "{kya} low cgpa par drop kar dete {hain}"]),
    _i(C_POL, "repeat_failed_course", "howto", 2,
       vp=["repeat a failed course", "re register a course i failed", "clear an f grade"],
       obj=["repeating a failed course", "course repeat"], robj=["fail course", "course repeat"],
       rvp=["fail course dobara parhne", "course repeat karne"]),
    _i(C_POL, "leave_application", "howto", 2,
       vp=["apply for leave from classes", "submit a leave application", "get medical leave from classes"],
       obj=["leave application", "medical leave"], robj=["leave application", "chutti"],
       rvp=["chutti ki application dene", "leave apply karne"]),
    # ---------------- Graduation (4)
    _i(C_GRAD, "convocation_date", "schedule", 2,
       obj=["convocation", "graduation ceremony", "convocation ceremony"], robj=["convocation"]),
    _i(C_GRAD, "convocation_registration", "howto", 2,
       vp=["register for convocation", "apply for the convocation", "get my convocation gown"],
       obj=["convocation registration", "convocation form"], robj=["convocation registration", "convocation form"],
       rvp=["convocation ke liye register karne", "convocation form jama karwane"]),
    _i(C_GRAD, "degree_clearance", "howto", 2,
       vp=["get my clearance form signed", "complete the degree clearance", "get no dues clearance"],
       obj=["clearance form", "degree clearance"], robj=["clearance form", "clearance"],
       rvp=["clearance form sign karwane", "clearance karwane"]),
    _i(C_GRAD, "graduation_requirements", "custom", 3,
       en=["how many credit hours are needed to graduate", "what are the degree completion requirements",
           "graduation requirements for bs", "minimum cgpa to graduate", "do i need an internship to graduate",
           "is a final year project compulsory", "how do i know if i am eligible to graduate",
           "degree completion checklist"],
       ru=["degree complete karne ke {liye} {kitni} credit hours {chahiye}", "graduation ke {liye} {kya} zaroori {hai}",
           "{kya} fyp compulsory {hai}"]),
]

# One-off personal / case-specific questions: same topic vocabulary as the FAQ, two wordings per
# situation, optional personal details (dates, reference numbers, rooms, course codes) and an
# optional extra clause.  Each distinct core question (before typing noise) has its own answer.
ONE_OFF_EN = [
    "my {doc} application{on_date} is still pending{ref_clause}{extra}",
    "i applied for my {doc}{on_date} but have not received it yet{ref_clause}{extra}",
    "i paid my {feeitem}{on_date} through {channel} but it is not showing on my portal yet{extra}",
    "my {feeitem} payment by {channel} is still not reflected{since}{extra}",
    "i was ill{on_date} and missed the {course} {assess}, can my case be considered{extra}",
    "i could not attend my {course}{code_opt} {assess} because of {reason2}, can i take it later{extra}",
    "the {course} teacher has not uploaded the {item} on lms{week_clause}{extra}",
    "{item} for {course}{code_opt} are still not on lms, who should i ask{extra}",
    "can my {relative} collect my {doc} because i will be in {city}{until}{extra}",
    "i am in {city} right now, can my {relative} pick up my {doc} for me{ref_clause}{extra}",
    "i got {grade} in {course}{code_opt} but my {assess} marks seem to be missing{extra}",
    "my {assess} marks in {course}{code_opt} are not added to my total{extra}",
    "the {facility} in my hostel room{room_opt} has not been working{since}{extra}",
    "{facility} in our hostel room{room_opt} is broken and nobody came to fix it{extra}",
    "i need a letter for {purpose} addressed to {org}{before}{extra}",
    "can the university give me a letter for {purpose}{before}{extra}",
    "my scholarship installment{for_month} has not reached my bank account{acct_opt}{extra}",
    "i have not received my scholarship money yet{since}{extra}",
    "i want to change my {changething} after the {event} because of {reason}{reg_opt}{extra}",
    "is it too late to change my {changething}{before}, i have {reason}{extra}",
    "my {doc} shows the wrong {field}{before_corr}{extra}",
    "there is a mistake in the {field} printed on my {doc}{ref_clause}{extra}",
    "will {course}{code_opt} be offered in the {season} semester, i need it to graduate{extra}",
    "i need {course}{code_opt} to complete my degree, is it offered in {season}{extra}",
    "my {assess} for {course} clashes with {course2}{on_date}, what should i do{extra}",
    "{course} and {course2} papers are at the same time{on_date}{extra}",
    "i paid the {feeitem} twice by mistake{on_date}, how do i get one payment back{extra}",
    "my {feeitem} was deducted two times from my account{on_date}{extra}",
    "my {relative} is in hospital, can i get an extension for the {course} {assess}{due}{extra}",
    "because of a family emergency i need more time for my {course} {assess}{due}{extra}",
    "our fyp supervisor{group_opt} has left the university, who will supervise us now{extra}",
    "our project supervisor resigned, what happens to our fyp{group_opt}{extra}",
    "my attendance for {course}{on_date} was marked absent but i was present{extra}",
    "i was marked absent in {course}{on_date} by mistake, how can it be corrected{extra}",
]
ONE_OFF_RU = [
    "mera {doc}{ru_since} pending {hai}{ref_clause}{extra}",
    "{doc} ke liye{ru_on_date} apply kiya tha lekin abhi tak nahi mila{extra}",
    "{course}{code_opt} ke {assess} mein mere marks kam lage hain, {grade} aya {hai}{extra}",
    "maine{ru_on_date} {feeitem} jama karwai thi lekin portal par show nahi ho rahi{extra}",
    "hostel room{room_opt} mein {facility} kharab {hai}, koi theek karne nahi aya{extra}",
    "{course} aur {course2} ka paper{ru_on_date} ek hi time par {hai}{extra}",
    "{course} ki class mein{ru_on_date} main present tha lekin absent laga diya{extra}",
    "mere {relative} hospital mein hain, {course}{code_opt} ka {assess} baad mein de sakta hun {kya}{extra}",
    "scholarship ke paise{ru_since} abhi tak account mein nahi aaye{extra}",
    "mujhe {purpose} ke liye university se letter chahiye{before}{extra}",
]
EXTRA_EN = [", i have already emailed the office", ", this is urgent for me", ", i have been waiting for two weeks",
            ", my advisor told me to ask here", ", please check my case", ", nobody is replying at the office",
            ", i visited the office twice", ", what should i do now", ", is there any solution"]
EXTRA_RU = [", office walay jawab nahi de rahe", ", bohat urgent hai", ", do hafte se wait kar raha hun",
            ", please mera case check karein", ", ab kya karun"]
_SUBJECTS = ["data structures", "linear algebra", "calculus", "machine learning", "deep learning",
             "operating systems", "database systems", "computer networks", "software engineering", "statistics",
             "english composition", "islamic studies", "pakistan studies", "physics", "digital logic",
             "cloud computing", "artificial intelligence", "compiler construction", "discrete mathematics",
             "probability"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
ONE_OFF_SLOTS = {
    "doc": ["transcript", "degree", "character certificate", "migration certificate", "enrollment letter",
            "provisional certificate", "fee refund", "scholarship", "hostel allotment"],
    "feeitem": ["semester fee", "hostel fee", "transport fee", "exam fee", "library fine", "admission fee"],
    "channel": ["mobile banking", "the bank branch", "an atm", "internet banking", "a mobile wallet"],
    "course": _SUBJECTS, "course2": _SUBJECTS,
    "assess": ["quiz", "midterm", "final exam", "assignment", "lab exam", "presentation", "viva", "project"],
    "item": ["lecture slides", "assignment marks", "quiz results", "lab manual", "course outline", "midterm marks",
             "recorded lectures"],
    "relative": ["father", "mother", "brother", "sister", "uncle", "cousin"],
    "city": ["lahore", "karachi", "islamabad", "multan", "sialkot", "gujranwala", "peshawar", "quetta",
             "sargodha", "jhang", "sahiwal", "bahawalpur"],
    "grade": ["a", "b plus", "b", "c plus", "c", "d", "f"],
    "facility": ["fan", "light", "geyser", "water supply", "air cooler", "door lock", "wifi", "window"],
    "purpose": ["a visa application", "a bank account", "an internship", "a passport application",
                "a scholarship abroad", "a job interview", "a hostel outside campus"],
    "org": ["the embassy", "a software company", "a bank", "the passport office", "a hospital", "a research lab"],
    "changething": ["program", "section", "major", "elective", "supervisor", "fyp group", "shift"],
    "event": ["midterm", "first month", "add drop period", "summer break"],
    "reason": ["timing issues", "a health problem", "transport problems", "a clash with my job", "family reasons"],
    "reason2": ["illness", "a family emergency", "a road accident", "a death in the family", "high fever",
                "a transport strike"],
    "field": ["date of birth", "father name", "cnic number", "program name", "registration number", "session year"],
    "season": ["spring", "fall", "summer"],
}
ONE_OFF_SPECIAL = {
    "date": lambda r: f"{int(r.integers(1, 29))} {MONTHS[int(r.integers(0, 12))]}",
    "month": lambda r: MONTHS[int(r.integers(0, 12))],
    "ref": lambda r: str(int(r.integers(10_000, 1_000_000))),
    "room": lambda r: str(int(r.integers(101, 460))),
    "digits": lambda r: f"{int(r.integers(0, 10_000)):04d}",
    "week": lambda r: str(int(r.integers(2, 15))),
    "code": lambda r: f"{['cs', 'ai', 'se', 'math', 'eng', 'phy', 'stat', 'mgt'][int(r.integers(0, 8))]}"
                      f"-{int(r.integers(100, 500))}",
}
# Optional personal details: slot -> (text when present, text when absent).  Every one-off wording has at
# least one, and "present" text always contains a digit or a month name.
OPT_SPECIFIC = {
    "on_date": (" on {date}", ""), "since": (" since {date}", ""), "ref_clause": (", reference number {ref}", ""),
    "until": (" until {date}", ""), "code_opt": (" {code}", ""), "room_opt": (" {room}", ""),
    "acct_opt": (" ending {digits}", ""), "group_opt": (" for group {ref}", ""), "due": (" due on {date}", ""),
    "week_clause": (" since week {week}", " for many weeks"), "before": (" before {date}", ""),
    "before_corr": (", it must be corrected before {date}", ", how can it be corrected"),
    "for_month": (" for {month}", ""), "reg_opt": (", my registration number ends with {digits}", ""),
    "ru_on_date": (" {date} ko", ""), "ru_since": (" {date} se", ""),
}
# Personal-details guard used by the "guarded" policy: any digit or month name in the normalised text.
SPECIFICS_RE = re.compile(r"\d|\b(?:" + "|".join(MONTHS) + r")\b")

# Typing noise (applied to every question, FAQ or one-off)
GREETINGS = ["hi", "hello", "aoa", "assalam o alaikum", "salam", "hello sir", "dear sir", "hi there", "good morning"]
ASK_EN = ["please tell me", "can you tell me", "plz tell", "kindly tell", "i want to ask", "quick question"]
ASK_RU = ["mujhe ye batayen", "ye bata dein", "plz batayen", "ek sawal tha"]
PROGRAMS = ["bs ai", "bs cs", "bs se", "bba", "bs english", "bs psychology", "pharm d", "dpt", "mba", "ms cs",
            "bs math", "bs physics"]
CONTEXT_EN = ["i am a {prog} student", "{prog} student here", "i am in {sem} semester of {prog}"]
CONTEXT_RU = ["main {prog} ka student hun", "main {prog} {sem} semester mein hun"]
SEMS = ["1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th"]
SUFFIXES = ["thanks", "thank you", "jazakallah", "asap", "urgent", "please reply", "please help", "shukriya", "thx"]
CHAT_SPEAK = {"you": "u", "please": "plz", "what": "wht", "are": "r", "because": "bcz", "thanks": "thx",
              "semester": "sem", "university": "uni", "information": "info", "assignment": "assignmnt"}
KEY_NEIGHBOURS = {"a": "sq", "b": "vn", "c": "xv", "d": "sf", "e": "wr", "f": "dg", "g": "fh", "h": "gj",
                  "i": "uo", "j": "hk", "k": "jl", "l": "k", "m": "n", "n": "bm", "o": "ip", "p": "o",
                  "q": "w", "r": "et", "s": "ad", "t": "ry", "u": "yi", "v": "cb", "w": "qe", "x": "zc",
                  "y": "tu", "z": "x"}

PH = re.compile(r"\{(\w+)\}")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def norm_text(s: str) -> str:
    """Cache key normalisation: lower case, punctuation removed, single spaces."""
    return _NON_ALNUM.sub(" ", s.lower()).strip()


_CUM = {}


def pick(values, r, a=SLOT_SKEW):
    n = len(values)
    if n == 1:
        return values[0]
    key = (n, a)
    if key not in _CUM:
        w = 1.0 / np.arange(1, n + 1) ** a
        _CUM[key] = list(np.cumsum(w / w.sum()))
    return values[min(bisect.bisect_right(_CUM[key], r.random()), n - 1)]


def compile_tpl(t):
    return PH.split(t)  # even index = literal text, odd index = slot name


def render(parts, fields, r, canonical=False):
    out = []
    for k, p in enumerate(parts):
        if k % 2 == 0:
            out.append(p)
        else:
            vals = fields[p] if p in fields else SLOTS[p]
            out.append(vals[0] if canonical else pick(vals, r))
    return "".join(out)


def _frame_ok(t, fields):
    return all((name in fields) or (name in SLOTS) for name in PH.findall(t))


def build_intents():
    """Expand INTENT_SPECS into intents with 8-12 templates each (deterministic)."""
    r = rng("s8_faq_templates")
    intents = []
    for iid, spec in enumerate(INTENT_SPECS):
        fields = spec["fields"]
        fam = FRAMES[spec["family"]]
        en_frames = [t for t in fam["en"] if _frame_ok(t, fields)]
        ru_frames = [t for t in fam["ru"] if _frame_ok(t, fields)]
        en_frames = [en_frames[k] for k in r.permutation(len(en_frames))]
        ru_frames = [ru_frames[k] for k in r.permutation(len(ru_frames))]
        n_total = int(r.integers(8, 13))                      # 8..12 templates
        ru_all = spec["ru"] + ru_frames
        n_ru = min(len(ru_all), max(2, round(0.3 * n_total)))
        ru = ru_all[:n_ru]
        en_all = spec["en"] + en_frames
        en = en_all[:max(0, n_total - n_ru)]
        if len(en) + len(ru) < 8:                              # top up if a family is short
            en = en_all[:8 - len(ru)]
        en = [en[k] for k in r.permutation(len(en))]           # random "most common phrasing"
        ru = [ru[k] for k in r.permutation(len(ru))]
        for t in en + ru:
            assert _frame_ok(t, fields), (spec["key"], t)
        intents.append({"intent_id": iid, "key": spec["key"], "category": spec["category"],
                        "family": spec["family"], "tier": spec["tier"], "fields": fields,
                        "templates_en": en, "templates_ru": ru,
                        "c_en": [compile_tpl(t) for t in en], "c_ru": [compile_tpl(t) for t in ru]})
    return intents


def add_noise(text, r, ru):
    # order of the optional prefixes: greeting, context, ask  ("hi, i am a bs ai student, please tell me ...")
    if r.random() < NOISE["ask_prefix"]:
        text = f"{pick(ASK_RU if ru else ASK_EN, r, 0.3)} {text}"
    if r.random() < NOISE["context_prefix"]:
        ctx = pick(CONTEXT_RU if ru else CONTEXT_EN, r, 0.0)
        ctx = ctx.replace("{prog}", pick(PROGRAMS, r, 0.0)).replace("{sem}", pick(SEMS, r, 0.0))
        text = f"{ctx}, {text}"
    if r.random() < NOISE["greeting"]:
        text = f"{pick(GREETINGS, r, 0.5)}, {text}"
    if r.random() < NOISE["suffix"]:
        text = f"{text} {pick(SUFFIXES, r, 0.4)}"
    words = text.split(" ")
    if r.random() < NOISE["chat_speak"]:
        words = [CHAT_SPEAK.get(w, w) if r.random() < 0.7 else w for w in words]
    if r.random() < NOISE["typo"]:
        n_typos = 2 if r.random() < NOISE["second_typo_given_typo"] else 1
        for _ in range(n_typos):
            cand = [k for k, w in enumerate(words) if len(w) >= 4 and w.isalpha()]
            if not cand:
                break
            k = cand[int(r.integers(0, len(cand)))]
            w = words[k]
            i = int(r.integers(1, len(w) - 1))
            op = r.random()
            if op < 0.30:
                w = w[:i] + w[i + 1] + w[i] + w[i + 2:]          # swap neighbours
            elif op < 0.55:
                w = w[:i] + w[i + 1:]                            # drop a letter
            elif op < 0.80:
                w = w[:i] + w[i] + w[i:]                         # double a letter
            else:
                nb = KEY_NEIGHBOURS.get(w[i], w[i])
                w = w[:i] + nb[int(r.integers(0, len(nb)))] + w[i + 1:]  # neighbouring key
            words[k] = w
    text = " ".join(words)
    if r.random() < 0.5:
        text = text[:1].upper() + text[1:]
    if r.random() < 0.6:
        text += "?"
    return text


def faq_question(intent, r):
    ru = bool(intent["c_ru"]) and r.random() < ROMAN_URDU_SHARE
    parts = pick(intent["c_ru"] if ru else intent["c_en"], r, TEMPLATE_SKEW)
    return add_noise(render(parts, intent["fields"], r), r, ru)



_ONE_EN = [compile_tpl(t) for t in ONE_OFF_EN]
_ONE_RU = [compile_tpl(t) for t in ONE_OFF_RU]
for _p in _ONE_EN + _ONE_RU:
    assert any(nm in OPT_SPECIFIC for nm in _p[1::2]), "".join(_p)


def _fill_special(tpl, r):
    return PH.sub(lambda mo: ONE_OFF_SPECIAL[mo.group(1)](r), tpl)


def one_off_question(r):
    """One personal question. Returns (raw text with typing noise, normalised core text before noise)."""
    ru = r.random() < ROMAN_URDU_SHARE
    parts = pick(_ONE_RU if ru else _ONE_EN, r, 0.0)
    opts = [nm for nm in parts[1::2] if nm in OPT_SPECIFIC]
    present = set()
    if r.random() >= ONE_OFF_NO_SPECIFICS_SHARE:              # this question carries personal details
        present = {nm for nm in opts if r.random() < ONE_OFF_SPECIFIC_SLOT_P}
        if not present:
            present = {opts[int(r.integers(0, len(opts)))]}
    out = []
    for k, p in enumerate(parts):
        if k % 2 == 0:
            out.append(p)
        elif p in OPT_SPECIFIC:
            out.append(_fill_special(OPT_SPECIFIC[p][0 if p in present else 1], r))
        elif p == "extra":
            out.append(pick(EXTRA_RU if ru else EXTRA_EN, r, 0.0) if r.random() < ONE_OFF_EXTRA_P else "")
        elif p in ONE_OFF_SLOTS:
            out.append(pick(ONE_OFF_SLOTS[p], r, 0.0))
        else:
            out.append(pick(SLOTS[p], r))
    core = "".join(out)
    return add_noise(core, r, ru), norm_text(core)


def has_specifics(norm):
    return SPECIFICS_RE.search(norm) is not None


# =============================================================================================
# 3. Traffic: Zipf intent popularity + one-off questions, common random numbers across scenarios
# =============================================================================================
def zipf_cdf(s, n):
    w = 1.0 / np.arange(1, n + 1) ** s
    return np.cumsum(w / w.sum())


def make_plan(s, p, u_mix, u_int, rank_to_intent):
    n_int = len(rank_to_intent)
    is_one = u_mix < p
    rank_idx = np.minimum(np.searchsorted(zipf_cdf(s, n_int), u_int, side="right"), n_int - 1)
    return is_one, rank_to_intent[rank_idx]


# =============================================================================================
# 4. TF-IDF embedding (word 1-2 grams + char 3-5 grams) and exact all-pairs neighbour lists
# =============================================================================================
class Embedder:
    def __init__(self, fit_texts):
        self.vw = TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2, dtype=np.float32)
        self.vc = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2, dtype=np.float32)
        self.vw.fit(fit_texts)
        self.vc.fit(fit_texts)
        self.ww = math.sqrt(WORD_WEIGHT)
        self.wc = math.sqrt(1.0 - WORD_WEIGHT)
        self.n_features = len(self.vw.vocabulary_) + len(self.vc.vocabulary_)

    def __call__(self, texts):
        w = self.vw.transform(texts)
        c = self.vc.transform(texts)
        x = sp.hstack([w * self.ww, c * self.wc], format="csr", dtype=np.float32)
        return normalize(x, norm="l2", copy=False)   # rows with one empty block = the other block alone


def all_pairs_above(X, floor, block=1024, dense_df_frac=0.004):
    """Exact cosine similarities >= floor among all rows of X (L2-normalised CSR).

    Frequent features go through dense BLAS, rare features through sparse products; the two
    partial dot products are summed, so the result is exact (float32 arithmetic).
    Returns (i, j, s) with i < j.
    """
    n = X.shape[0]
    xc = X.tocsc()
    df = np.diff(xc.indptr)
    cut = max(32, int(dense_df_frac * n))
    dense_cols = np.where(df >= cut)[0]
    rare_cols = np.where(df < cut)[0]
    xd = np.ascontiguousarray(xc[:, dense_cols].toarray(), dtype=np.float32)
    xr = xc[:, rare_cols].tocsr()
    xr_t = xr.T.tocsr()
    I, J, S = [], [], []
    for a in range(0, n, block):
        b = min(n, a + block)
        sim = xd[a:b] @ xd[a:].T                                   # (b-a) x (n-a)
        rr = (xr[a:b] @ xr_t).tocoo()
        keep = rr.col >= a
        sim[rr.row[keep], rr.col[keep] - a] += rr.data[keep]
        head = sim[:, :b - a]
        head[np.tril_indices(b - a)] = -1.0                        # keep j > i only (self added later)
        r_, c_ = np.nonzero(sim >= floor)
        I.append((r_ + a).astype(np.int32))
        J.append((c_ + a).astype(np.int32))
        S.append(sim[r_, c_].astype(np.float32))
    info = {"n_rows": int(n), "n_features": int(X.shape[1]), "dense_features": int(len(dense_cols)),
            "dense_df_cut": int(cut)}
    return np.concatenate(I), np.concatenate(J), np.concatenate(S), info


def build_neighbour_lists(i, j, s, n):
    """Symmetric neighbour lists (self included with sim 1), sorted by similarity desc then id."""
    diag = np.arange(n, dtype=np.int32)
    rows = np.concatenate([i, j, diag])
    cols = np.concatenate([j, i, diag])
    vals = np.concatenate([s, s, np.ones(n, dtype=np.float32)])
    order = np.lexsort((cols, -vals, rows))
    rows, cols, vals = rows[order], cols[order], vals[order]
    ptr = np.zeros(n + 1, dtype=np.int64)
    ptr[1:] = np.cumsum(np.bincount(rows, minlength=n))
    cuts = {}
    for t in THRESHOLDS:
        cuts[t] = np.bincount(rows[vals >= np.float32(t)], minlength=n).astype(np.int64)
    return ptr, cols, vals, cuts


# =============================================================================================
# 5. LRU semantic cache simulation (uses the exact neighbour lists)
# =============================================================================================
MISS, CORRECT, FALSE, BYPASS = 0, 1, 2, 3


def simulate(seq_u, seq_int, cap, cut, nb_ptr, nb_ids, n_u, bypass=None, admit=None, snap_at=()):
    """Outcome per question: 0 miss (cloud answers), 1 correct hit, 2 false hit, 3 bypassed (cloud answers).

    Lookup: best cached question with cosine >= threshold.  Hit -> return its answer id and refresh
    its recency (the new text is NOT inserted).  Miss -> the cloud RAG answer is assumed correct and
    the question is inserted with that answer id (unless `admit` says no); evict LRU if full.
    `bypass` questions never touch the cache.
    """
    in_cache = np.zeros(n_u, dtype=bool)
    c_int = {}
    lru = OrderedDict()
    out = np.zeros(len(seq_u), dtype=np.int8)
    snaps = {}
    snap_at = sorted(set(snap_at))
    si = 0
    for t in range(len(seq_u)):
        while si < len(snap_at) and snap_at[si] == t:
            snaps[t] = {k: c_int[k] for k in lru}
            si += 1
        if bypass is not None and bypass[t]:
            out[t] = BYPASS
            continue
        u = seq_u[t]
        it = seq_int[t]
        n = cut[u]
        if n == 1:                                   # nothing else is that similar: exact text only
            if in_cache[u]:
                lru.move_to_end(u)
                out[t] = CORRECT if c_int[u] == it else FALSE
                continue
        else:
            a = nb_ptr[u]
            m = in_cache[nb_ids[a:a + n]]
            k = int(m.argmax())
            if m[k]:
                c = int(nb_ids[a + k])
                lru.move_to_end(c)
                out[t] = CORRECT if c_int[c] == it else FALSE
                continue
        if admit is not None and not admit[t]:
            continue
        lru[u] = None
        in_cache[u] = True
        c_int[u] = it
        if len(lru) > cap:
            old, _ = lru.popitem(last=False)
            in_cache[old] = False
            del c_int[old]
    return out, snaps, {k: c_int[k] for k in lru}


def simulate_exact(seq_u, seq_int, cap, bypass=None, admit=None):
    """Plain key-value cache: hit only if the same normalised text is still cached."""
    lru = OrderedDict()
    out = np.zeros(len(seq_u), dtype=np.int8)
    for t in range(len(seq_u)):
        if bypass is not None and bypass[t]:
            out[t] = BYPASS
            continue
        u = seq_u[t]
        if u in lru:
            lru.move_to_end(u)
            out[t] = CORRECT if lru[u] == seq_int[t] else FALSE
        elif admit is None or admit[t]:
            lru[u] = seq_int[t]
            if len(lru) > cap:
                lru.popitem(last=False)
    return out


def metrics(out, start=WARMUP):
    o = out[start:]
    hit = float(((o == CORRECT) | (o == FALSE)).mean())
    false = float((o == FALSE).mean())
    return {"n_scored": int(len(o)), "hit_rate": hit, "correct_hit_rate": float((o == CORRECT).mean()),
            "false_hit_rate": false, "false_share_of_hits": (false / hit) if hit > 0 else 0.0,
            "bypass_share": float((o == BYPASS).mean())}


def pick_optimum(df):
    """Max hit rate s.t. false_hit_rate <= 1 %; ties: lower false-hit rate, smaller cache, higher threshold."""
    feas = df[df.false_hit_rate <= FALSE_HIT_LIMIT]
    if feas.empty:
        return None
    b = feas.sort_values(["hit_rate", "false_hit_rate", "cache_size", "threshold"],
                         ascending=[False, True, True, False]).iloc[0]
    return {"cache_size": int(b.cache_size), "threshold": float(b.threshold), "hit_rate": float(b.hit_rate),
            "correct_hit_rate": float(b.correct_hit_rate), "false_hit_rate": float(b.false_hit_rate),
            "false_share_of_hits": float(b.false_share_of_hits), "bypass_share": float(b.bypass_share),
            "n_feasible_configs": int(len(feas))}


def run_grid(seq_u, seq_int, nb, bypass=None, admit=None, keep=False):
    rows, finals, outs = [], {}, {}
    for cap in CACHE_SIZES:
        for tau in THRESHOLDS:
            out, _, fk = simulate(seq_u, seq_int, cap, nb["cut"][tau], nb["ptr"], nb["ids"], nb["n_u"],
                                  bypass=bypass, admit=admit)
            m, mw = metrics(out), metrics(out, start=0)
            rows.append({"matcher": "tfidf_semantic", "cache_size": cap, "threshold": tau, **m,
                         "hit_rate_incl_warmup": mw["hit_rate"], "false_hit_rate_incl_warmup": mw["false_hit_rate"]})
            if keep:
                finals[(cap, tau)] = fk
                outs[(cap, tau)] = out
        out = simulate_exact(seq_u, seq_int, cap, bypass=bypass, admit=admit)
        m, mw = metrics(out), metrics(out, start=0)
        rows.append({"matcher": "exact_text", "cache_size": cap, "threshold": float("nan"), **m,
                     "hit_rate_incl_warmup": mw["hit_rate"], "false_hit_rate_incl_warmup": mw["false_hit_rate"]})
    return pd.DataFrame(rows), finals, outs


def outage_eval(tr, snaps, starts, n_q, tau, nb, bypass, pk_best, pk_int, tau_pack=None):
    """Counterfactual WAN outage: frozen cache snapshot + offline FAQ pack, same TF-IDF matcher.

    The pack uses the cache threshold unless `tau_pack` is given (secondary variant)."""
    tau32 = float(np.float32(tau if tau_pack is None else tau_pack))   # pack threshold
    cut = nb["cut"][tau]
    cnt = {"cache": [0, 0], "pack": [0, 0], "union": [0, 0]}
    src = {"cache": 0, "offline_pack": 0}
    per_window, total, n_byp = [], 0, 0
    for st, k in zip(starts, n_q):
        frozen = snaps[int(st)]
        mask = np.zeros(nb["n_u"], dtype=bool)
        if frozen:
            mask[np.fromiter(frozen.keys(), dtype=np.int64)] = True
        ok = 0
        for t in range(int(st), int(st) + int(k)):
            if bypass is not None and bypass[t]:
                n_byp += 1
                continue
            u, it = tr["u"][t], tr["intent"][t]
            a, n = nb["ptr"][u], cut[u]
            mm = mask[nb["ids"][a:a + n]]
            j = int(mm.argmax())
            if mm[j]:
                cs, ci = float(nb["sim"][a + j]), frozen[int(nb["ids"][a + j])]
            else:
                cs, ci = -1.0, None
            ps, pi = pk_best[u], pk_int[u]
            if cs >= 0:
                cnt["cache"][0 if ci == it else 1] += 1
            if ps >= tau32:
                cnt["pack"][0 if pi == it else 1] += 1
            if cs >= 0 or ps >= tau32:
                use_cache = cs >= ps
                lab = ci if use_cache else pi
                cnt["union"][0 if lab == it else 1] += 1
                src["cache" if use_cache else "offline_pack"] += 1
                ok += int(lab == it)
        per_window.append(ok / k)
        total += int(k)
    frac = {key: {"answered_correct": v[0] / total, "answered_wrong": v[1] / total,
                  "unanswered": 1.0 - (v[0] + v[1]) / total} for key, v in cnt.items()}
    n_union = max(1, sum(cnt["union"]))
    return {"questions_evaluated": total, "bypassed_share": n_byp / total, "cache_only": frac["cache"],
            "offline_pack_only": frac["pack"], "cache_plus_pack": frac["union"],
            "answer_source_share_within_union": {k: v / n_union for k, v in src.items()},
            "per_window_answerable_p10_p50_p90": [float(np.percentile(per_window, q)) for q in (10, 50, 90)]}


def clean_json(o):
    """NaN/inf -> None and numpy scalars -> Python, so strict JSON parsers accept the result."""
    if isinstance(o, dict):
        return {str(k): clean_json(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean_json(v) for v in o]
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return float(o) if math.isfinite(float(o)) else None
    if isinstance(o, np.ndarray):
        return clean_json(o.tolist())
    return o


# =============================================================================================
# main
# =============================================================================================
def main():
    A = load_assumptions()
    students = A["scenario"]["students"]["value"]
    q_per_student = A["chatbot_traffic"]["questions_per_student_per_weekday"]["value"]
    q_per_day = students * q_per_student
    exam_factor = A["chatbot_traffic"]["exam_week_factor"]["value"]
    outage_cfg = A["network"]["wan_outage_duration_min"]["value"]
    outages_per_month = A["network"]["wan_outages_per_month"]["value"]
    placeholder_hit = A["chatbot_traffic"]["semantic_cache_hit_rate"]

    # ---------------------------------------------------------------- FAQ space
    intents = build_intents()
    n_int = len(intents)
    tieb = rng("s8_rank").random(n_int)
    rank_order = sorted(range(n_int), key=lambda k: (intents[k]["tier"], tieb[k]))
    rank_to_intent = np.array(rank_order, dtype=np.int64)
    zipf_base = np.diff(np.concatenate([[0.0], zipf_cdf(BASE_ZIPF_S, n_int)]))
    for rank, iid in enumerate(rank_order):
        intents[iid]["zipf_rank"] = rank + 1
        intents[iid]["zipf_share_of_faq_traffic"] = float(zipf_base[rank])
    n_tmpl = sum(len(x["templates_en"]) + len(x["templates_ru"]) for x in intents)
    log(f"FAQ space: {n_int} intents, {n_tmpl} templates")

    # ---------------------------------------------------------------- history sample (IDF fit + pack)
    rh = rng("s8_history_text")
    h_mix = rng("s8_history_mix").random(HISTORY_N)
    h_int = rng("s8_history_intent").random(HISTORY_N)
    h_one, h_seq = make_plan(BASE_ZIPF_S, BASE_ONE_OFF, h_mix, h_int, rank_to_intent)
    hist_texts = [norm_text(one_off_question(rh)[0] if h_one[t] else faq_question(intents[h_seq[t]], rh))
                  for t in range(HISTORY_N)]
    hist_counts = np.bincount(h_seq[~h_one], minlength=n_int)
    pack_ids = sorted(range(n_int), key=lambda k: (-hist_counts[k], k))[:OFFLINE_PACK_SIZE]
    pack_set = set(pack_ids)
    for x in intents:
        x["in_offline_pack"] = x["intent_id"] in pack_set
    emb = Embedder(hist_texts)
    log(f"TF-IDF fitted on {HISTORY_N:,} history questions: {emb.n_features:,} features")

    # ---------------------------------------------------------------- scenario traffic
    u_mix = rng("s8_traffic_mix").random(N_QUESTIONS)
    u_int = rng("s8_traffic_intent").random(N_QUESTIONS)
    plans = {name: make_plan(s, p, u_mix, u_int, rank_to_intent) for name, s, p, _ in SCENARIOS}
    need_faq = np.zeros(n_int, dtype=np.int64)
    need_one = 0
    for is_one, seq in plans.values():
        need_faq = np.maximum(need_faq, np.bincount(seq[~is_one], minlength=n_int))
        need_one = max(need_one, int(is_one.sum()))
    pools = {}
    for iid in range(n_int):
        rp = rng(f"s8_pool_faq_{iid:03d}")
        pools[iid] = [faq_question(intents[iid], rp) for _ in range(int(need_faq[iid]))]
    ro = rng("s8_pool_one_off")
    one_pool = [one_off_question(ro) for _ in range(need_one)]
    core_id = {}
    one_lab = [10_000 + core_id.setdefault(core, len(core_id)) for _, core in one_pool]  # same core = same answer
    uid_of = {}
    traffic = {}
    for name, _, _, _ in SCENARIOS:
        is_one, seq = plans[name]
        nxt = np.zeros(n_int, dtype=np.int64)
        k_one = 0
        raw, sq_u, sq_i, byp = [], [], [], []
        for t in range(N_QUESTIONS):
            if is_one[t]:
                txt, lab = one_pool[k_one][0], one_lab[k_one]
                k_one += 1
            else:
                iid = int(seq[t])
                txt, lab = pools[iid][nxt[iid]], iid
                nxt[iid] += 1
            key = norm_text(txt)
            sq_u.append(uid_of.setdefault(key, len(uid_of)))
            sq_i.append(lab)
            raw.append(txt)
            byp.append(has_specifics(key))
        traffic[name] = {"raw": raw, "u": sq_u, "intent": sq_i, "is_one": is_one, "bypass": byp}
    texts = list(uid_of.keys())
    n_u = len(texts)
    log(f"traffic built: {len(SCENARIOS)} scenarios x {N_QUESTIONS:,} questions, {n_u:,} unique normalised texts")

    first_label, collide = {}, 0           # identical text for two different FAQ answers (ambiguous)
    for name in traffic:
        for u, lab in zip(traffic[name]["u"], traffic[name]["intent"]):
            if first_label.setdefault(u, lab) != lab and lab < 10_000 and first_label[u] < 10_000:
                collide += 1

    # ---------------------------------------------------------------- exact neighbour lists
    X = emb(texts)
    with Timer() as tm_pairs:
        pi, pj, ps, pair_info = all_pairs_above(X, SIM_FLOOR)
        nb_ptr, nb_ids, nb_sim, nb_cut = build_neighbour_lists(pi, pj, ps, n_u)
    del pi, pj, ps
    pair_info["seconds"] = round(tm_pairs.s, 1)
    log(f"all pairs >= {SIM_FLOOR}: {len(nb_ids) - n_u:,} directed pairs in {tm_pairs.s:.1f}s ({pair_info})")

    # validation 1: neighbour lists vs scikit-learn cosine_similarity (float64) on random rows
    rv = rng("s8_validate")
    rows = rv.choice(n_u, size=200, replace=False)
    X64 = X.astype(np.float64)
    exact = cosine_similarity(X64[rows], X64)
    max_err, missing = 0.0, 0
    for k, u in enumerate(rows):
        ex = exact[k].copy()
        ex[u] = 1.0
        a, b = nb_ptr[u], nb_ptr[u + 1]
        rec_row = np.zeros(n_u)
        rec_row[nb_ids[a:b]] = nb_sim[a:b]
        missing += int(((ex >= SIM_FLOOR + 1e-5) & (rec_row == 0)).sum())
        listed = rec_row > 0
        max_err = max(max_err, float(np.abs(rec_row[listed] - ex[listed]).max()))
        assert (ex[listed] >= SIM_FLOOR - 1e-5).all()
    assert missing == 0 and max_err < 1e-5, (missing, max_err)
    log(f"validation 1 passed: 200 rows vs sklearn cosine, max |error| = {max_err:.1e}")

    nb = {"ptr": nb_ptr.tolist(), "ids": nb_ids, "sim": nb_sim, "cut": {t: nb_cut[t].tolist() for t in THRESHOLDS},
          "n_u": n_u}

    # validation 2: replay 3,000 questions with brute-force lookups against the live cache
    tr = traffic["base"]
    v_cap, v_tau, v_n = 500, 0.75, 3000
    out_fast, _, _ = simulate(tr["u"][:v_n], tr["intent"][:v_n], v_cap, nb["cut"][v_tau], nb["ptr"], nb["ids"], n_u)
    lru, c_int, mism = OrderedDict(), {}, 0
    for t in range(v_n):
        u, it = tr["u"][t], tr["intent"][t]
        dec = MISS
        if lru:
            keys = np.fromiter(lru.keys(), dtype=np.int64)
            sims = (X[keys] @ X[u].T).toarray().ravel()
            sims[keys == u] = 1.0
            best = sims.max()
            if best >= np.float32(v_tau):
                c = int(keys[np.flatnonzero(sims >= best - 1e-6)].min())
                lru.move_to_end(c)
                dec = CORRECT if c_int[c] == it else FALSE
        if dec == MISS:
            lru[u] = None
            c_int[u] = it
            if len(lru) > v_cap:
                old, _ = lru.popitem(last=False)
                del c_int[old]
        mism += int(dec != out_fast[t])
    assert mism == 0, f"brute-force replay mismatch on {mism} of {v_n} questions"
    log(f"validation 2 passed: {v_n:,} questions replayed with brute-force lookups, 0 mismatches")

    # ---------------------------------------------------------------- grids
    grid_specs = [("plain_base", "base", "plain"), ("guarded_base", "base", "guarded"),
                  ("ideal_filter_base", "base", "ideal_filter"), ("plain_no_one_off", "no_one_off", "plain")]
    grids, finals, outs_plain = {}, {}, {}
    with Timer() as tm_grid:
        for gname, tname, pol in grid_specs:
            trs = traffic[tname]
            byp = trs["bypass"] if pol == "guarded" else None
            adm = (~trs["is_one"]).tolist() if pol == "ideal_filter" else None
            df, fk, oo = run_grid(trs["u"], trs["intent"], nb, bypass=byp, admit=adm, keep=(gname == "plain_base"))
            df.insert(0, "grid", gname)
            df.insert(1, "traffic", tname)
            df.insert(2, "policy", pol)
            grids[gname] = df
            if gname == "plain_base":
                finals, outs_plain = fk, oo
    optima = {g: pick_optimum(df[df.matcher == "tfidf_semantic"]) for g, df in grids.items()}
    log(f"grids: {len(grid_specs)} x {len(CACHE_SIZES) * (len(THRESHOLDS) + 1)} configs in {tm_grid.s:.1f}s")
    for g, o in optima.items():
        log(f"  optimum {g}: {o}")
    if optima["plain_base"] is None:
        raise SystemExit("No plain-LRU configuration meets the 1 % false-hit limit - report this instead")
    rec = optima["plain_base"]
    C_REC, TAU_REC = rec["cache_size"], rec["threshold"]
    gp = grids["plain_base"]
    sem = gp[gp.matcher == "tfidf_semantic"]
    exact_rec = gp[(gp.matcher == "exact_text") & (gp.cache_size == C_REC)].iloc[0]
    o_rec = outs_plain[(C_REC, TAU_REC)]
    batches = np.array_split(o_rec[WARMUP:], 10)
    b_hit = np.array([((b == CORRECT) | (b == FALSE)).mean() for b in batches])
    b_fhr = np.array([(b == FALSE).mean() for b in batches])
    se_hit = float(b_hit.std(ddof=1) / math.sqrt(len(b_hit)))
    se_fhr = float(b_fhr.std(ddof=1) / math.sqrt(len(b_fhr)))
    is_one_arr = np.asarray(tr["is_one"])
    false_mask = o_rec[WARMUP:] == FALSE
    false_from_one_off = float(is_one_arr[WARMUP:][false_mask].mean()) if false_mask.any() else 0.0
    mid_tau = 0.80
    o_mid = outs_plain[(C_REC, mid_tau)][WARMUP:]
    fm = o_mid == FALSE
    false_from_one_off_mid = float(is_one_arr[WARMUP:][fm].mean()) if fm.any() else 0.0
    byp_arr = np.asarray(tr["bypass"])
    guard_stats = {"rule": "bypass if the normalised question contains a digit or a month name",
                   "bypass_share_all_questions": float(byp_arr[WARMUP:].mean()),
                   "one_off_questions_caught": float(byp_arr[is_one_arr].mean()),
                   "faq_questions_bypassed": float(byp_arr[~is_one_arr].mean())}

    # ---------------------------------------------------------------- sensitivity (plain LRU, headline config)
    sens_rows = []
    for name, s, p, desc in SCENARIOS:
        trs = traffic[name]
        out, _, _ = simulate(trs["u"], trs["intent"], C_REC, nb["cut"][TAU_REC], nb["ptr"], nb["ids"], n_u)
        ex = simulate_exact(trs["u"], trs["intent"], C_REC)
        m, me = metrics(out), metrics(ex)
        sens_rows.append({"scenario": name, "description": desc, "zipf_s": s, "one_off_share": p, "policy": "plain",
                          "cache_size": C_REC, "threshold": TAU_REC, **m, "exact_text_hit_rate": me["hit_rate"]})
    sens = pd.DataFrame(sens_rows)
    log("sensitivity done")

    # ---------------------------------------------------------------- outage coverage
    ro_ = rng("s8_outage")
    mu = math.log(outage_cfg["median"])
    sigma = (math.log(outage_cfg["p95"]) - mu) / 1.6448536
    q_per_min = q_per_day / 1440.0
    durations = np.exp(mu + sigma * ro_.standard_normal(OUTAGE_WINDOWS))
    n_q = np.minimum(np.maximum(1, np.round(durations * q_per_min)).astype(int), N_QUESTIONS - WARMUP)
    starts = np.array([int(ro_.integers(WARMUP, N_QUESTIONS - k + 1)) for k in n_q])
    pack_txt, pack_lab, seen = [], [], set()
    for iid in pack_ids:
        x = intents[iid]
        for parts in x["c_en"] + x["c_ru"]:
            tx = norm_text(render(parts, x["fields"], None, canonical=True))
            if tx not in seen:
                seen.add(tx)
                pack_txt.append(tx)
                pack_lab.append(iid)
    P = emb(pack_txt)
    pack_lab = np.array(pack_lab)
    win_pos = np.concatenate([np.arange(st, st + k) for st, k in zip(starts, n_q)])
    need_u = sorted({tr["u"][t] for t in win_pos.tolist()})
    Sp = (X[need_u] @ P.T).toarray()
    pk_best = dict(zip(need_u, Sp.max(axis=1).tolist()))
    pk_int = dict(zip(need_u, pack_lab[Sp.argmax(axis=1)].tolist()))
    _, snaps_plain, _ = simulate(tr["u"], tr["intent"], C_REC, nb["cut"][TAU_REC], nb["ptr"], nb["ids"], n_u,
                                 snap_at=starts.tolist())
    out_plain = outage_eval(tr, snaps_plain, starts, n_q, TAU_REC, nb, None, pk_best, pk_int)
    out_plain.update({"policy": "plain", "cache_size": C_REC, "threshold": TAU_REC})
    og = optima["guarded_base"]
    out_guard = None
    if og is not None:
        _, snaps_g, _ = simulate(tr["u"], tr["intent"], og["cache_size"], nb["cut"][og["threshold"]], nb["ptr"],
                                 nb["ids"], n_u, bypass=tr["bypass"], snap_at=starts.tolist())
        out_guard = outage_eval(tr, snaps_g, starts, n_q, og["threshold"], nb, tr["bypass"], pk_best, pk_int)
        out_guard.update({"policy": "guarded", "cache_size": og["cache_size"], "threshold": og["threshold"]})
    w_u = [tr["u"][t] for t in win_pos.tolist()]
    w_i = np.array([tr["intent"][t] for t in win_pos.tolist()])
    w_best = np.array([pk_best[u] for u in w_u])
    w_lab = np.array([pk_int[u] for u in w_u])
    pack_by_tau = [{"threshold": t,
                    "answered_correct": float(((w_best >= np.float32(t)) & (w_lab == w_i)).mean()),
                    "answered_wrong": float(((w_best >= np.float32(t)) & (w_lab != w_i)).mean())}
                   for t in THRESHOLDS]
    outage_answerable = out_plain["cache_plus_pack"]["answered_correct"]
    # secondary variant: the curated offline pack gets its own threshold, picked by the same 1 % rule
    # (max correct answers with wrong answers <= 1 % of outage questions; ties -> higher threshold)
    pack_sweep = []
    for t in THRESHOLDS:
        res = outage_eval(tr, snaps_plain, starts, n_q, TAU_REC, nb, None, pk_best, pk_int, tau_pack=t)
        pack_sweep.append({"pack_threshold": t, **res["cache_plus_pack"]})
    feas_p = [p_ for p_ in pack_sweep if p_["answered_wrong"] <= FALSE_HIT_LIMIT]
    tuned_pack = max(feas_p, key=lambda p_: (p_["answered_correct"], p_["pack_threshold"])) if feas_p else None
    pack_traffic_share = float(np.isin(np.array(tr["intent"][WARMUP:]), pack_ids).mean())
    mean_dur = math.exp(mu + sigma ** 2 / 2)
    outage_q_month = outages_per_month * mean_dur * q_per_min
    log(f"outage (plain): answerable {outage_answerable:.3%} over {out_plain['questions_evaluated']:,} questions")

    # ---------------------------------------------------------------- latency (real path, laptop)
    def lookup_latency(cache_ids, queries, n_warm):
        cache_txt = [texts[k] for k in cache_ids]
        Xc = emb(cache_txt)
        key_idx = {tx: k for k, tx in enumerate(cache_txt)}
        t_all, t_embed, t_search, n_exact = [], [], [], 0
        for k, raw in enumerate(queries):
            t0 = time.perf_counter_ns()
            q = norm_text(raw)
            j = key_idx.get(q)
            t1 = t2 = t0
            if j is None:
                t1 = time.perf_counter_ns()
                v = emb([q])
                t2 = time.perf_counter_ns()
                sims = (Xc @ v.T).toarray().ravel()
                j = int(sims.argmax())
                _ = sims[j] >= TAU_REC
            t3 = time.perf_counter_ns()
            if k >= n_warm:
                t_all.append(t3 - t0)
                if t1 != t0:
                    t_embed.append(t2 - t1)
                    t_search.append(t3 - t2)
                else:
                    n_exact += 1
        ms = np.array(t_all) / 1e6
        return {"n_measured": int(len(ms)), "median_ms": float(np.median(ms)),
                "p95_ms": float(np.percentile(ms, 95)), "mean_ms": float(ms.mean()),
                "median_vectorise_ms": float(np.median(t_embed) / 1e6) if t_embed else None,
                "median_search_ms": float(np.median(t_search) / 1e6) if t_search else None,
                "share_exact_key_fast_path": n_exact / max(1, len(ms))}

    q_lat = tr["raw"][WARMUP + 20_000: WARMUP + 20_000 + LAT_QUERIES]
    lat_rec = lookup_latency(list(finals[(C_REC, TAU_REC)].keys()), q_lat, LAT_WARM)
    lat_rows = []
    for cap in CACHE_SIZES:
        lr = lookup_latency(list(finals[(cap, TAU_REC)].keys()),
                            tr["raw"][WARMUP + 30_000: WARMUP + 30_000 + LAT_QUERIES_SWEEP], LAT_WARM_SWEEP)
        lat_rows.append({"cache_size": cap, "threshold": TAU_REC, **lr})
    lat = pd.DataFrame(lat_rows)
    log(f"latency at {C_REC}: median {lat_rec['median_ms']:.3f} ms, p95 {lat_rec['p95_ms']:.3f} ms")

    # ---------------------------------------------------------------- persist FAQ space
    faq_doc = {
        "_about": ("Synthetic FAQ intent space for S8 (TUF Assist semantic cache). Generic university-helpdesk "
                   "topics only. Question templates and answer ids only - no answer text, dates, amounts or "
                   "policies of any real university."),
        "generator": {"script": "sims/s8_semantic_cache.py", "rng_streams": ["s8_faq_templates", "s8_rank"],
                      "roman_urdu_share": ROMAN_URDU_SHARE, "template_skew": TEMPLATE_SKEW, "slot_skew": SLOT_SKEW,
                      "zipf_s_base": BASE_ZIPF_S, "noise_model": NOISE},
        "n_intents": n_int,
        "categories": sorted({x["category"] for x in intents}),
        "offline_pack": {"size": OFFLINE_PACK_SIZE,
                         "rule": f"top intents by frequency in a {HISTORY_N:,}-question history sample",
                         "intent_ids": pack_ids},
        "generic_slots": SLOTS,
        "intents": [{
            "intent_id": x["intent_id"], "key": x["key"], "category": x["category"], "question_type": x["family"],
            "popularity_tier": x["tier"], "zipf_rank": x["zipf_rank"],
            "zipf_share_of_faq_traffic": round(x["zipf_share_of_faq_traffic"], 6),
            "in_offline_pack": x["in_offline_pack"], "answer_id": f"ANS-{x['intent_id']:03d}",
            "slots": x["fields"], "templates_en": x["templates_en"], "templates_ru": x["templates_ru"],
            "n_templates": len(x["templates_en"]) + len(x["templates_ru"]),
            "canonical_question": render(x["c_en"][0], x["fields"], None, canonical=True)}
            for x in intents],
        "one_off_generator": {
            "note": "personal / case-specific questions; each distinct core question (before typing noise) has its "
                    "own answer id",
            "no_specifics_share": ONE_OFF_NO_SPECIFICS_SHARE, "specific_detail_p": ONE_OFF_SPECIFIC_SLOT_P,
            "extra_clause_p": ONE_OFF_EXTRA_P, "frames_en": ONE_OFF_EN, "frames_ru": ONE_OFF_RU,
            "optional_details": {k: v[0] for k, v in OPT_SPECIFIC.items()}},
    }
    (DATA / "faq_intents.json").write_text(json.dumps(faq_doc, indent=2))

    # ---------------------------------------------------------------- tables
    all_grid = pd.concat(list(grids.values()), ignore_index=True)
    all_grid["feasible_false_hit_le_1pct"] = all_grid["false_hit_rate"] <= FALSE_HIT_LIMIT
    all_grid["grid_optimum"] = False
    for g, o in optima.items():
        if o is not None:
            sel = ((all_grid.grid == g) & (all_grid.matcher == "tfidf_semantic") &
                   (all_grid.cache_size == o["cache_size"]) & (all_grid.threshold == o["threshold"]))
            all_grid.loc[sel, "grid_optimum"] = True
    all_grid["headline_recommended"] = ((all_grid.grid == "plain_base") & (all_grid.matcher == "tfidf_semantic") &
                                        (all_grid.cache_size == C_REC) & (all_grid.threshold == TAU_REC))
    grid_csv = all_grid.rename(columns={
        "hit_rate": "hit_rate_all_questions", "correct_hit_rate": "correct_hit_rate_all_questions",
        "false_hit_rate": "false_hit_rate_all_questions", "n_scored": "n_questions_scored_after_warmup",
        "bypass_share": "bypass_share_all_questions"})
    grid_csv.to_csv(TABLES / "s8_grid.csv", index=False, float_format="%.5f")
    sens.to_csv(TABLES / "s8_sensitivity.csv", index=False, float_format="%.5f")
    lat.to_csv(TABLES / "s8_latency.csv", index=False, float_format="%.4f")
    o_rows = []
    for res in [out_plain] + ([out_guard] if out_guard else []):
        for src_name in ("cache_only", "offline_pack_only", "cache_plus_pack"):
            o_rows.append({"variant": f"{res['policy']}_cache_shared_threshold", "cache_size": res["cache_size"],
                           "cache_threshold": res["threshold"], "pack_threshold": res["threshold"],
                           "source": src_name, **res[src_name]})
    for r_ in pack_by_tau:
        o_rows.append({"variant": "offline_pack_threshold_sweep", "cache_size": None, "cache_threshold": None,
                       "pack_threshold": r_["threshold"], "source": "offline_pack_only",
                       "answered_correct": r_["answered_correct"], "answered_wrong": r_["answered_wrong"],
                       "unanswered": 1 - r_["answered_correct"] - r_["answered_wrong"]})
    for r_ in pack_sweep:
        o_rows.append({"variant": "plain_cache_pack_threshold_sweep", "cache_size": C_REC, "cache_threshold": TAU_REC,
                       "pack_threshold": r_["pack_threshold"], "source": "cache_plus_pack",
                       "answered_correct": r_["answered_correct"], "answered_wrong": r_["answered_wrong"],
                       "unanswered": r_["unanswered"]})
    pd.DataFrame(o_rows).to_csv(TABLES / "s8_outage.csv", index=False, float_format="%.5f")

    # ---------------------------------------------------------------- figures
    plt = style()

    def series(gname, col):
        g = grids[gname]
        g = g[g.matcher == "tfidf_semantic"]
        return {t: [float(g[(g.cache_size == c) & (g.threshold == t)][col].iloc[0]) for c in CACHE_SIZES]
                for t in THRESHOLDS}

    hr, fh = series("plain_base", "hit_rate"), series("plain_base", "false_hit_rate")
    ex_hr = [float(gp[(gp.matcher == "exact_text") & (gp.cache_size == c)].hit_rate.iloc[0]) for c in CACHE_SIZES]

    def ramp(k, n):  # neutral ramp from slate to mid grey (kept dark enough to read)
        a = np.array([int(PALETTE["slate"][i:i + 2], 16) for i in (1, 3, 5)])
        b = np.array([int(PALETTE["grey1"][i:i + 2], 16) for i in (1, 3, 5)])
        c = a + (b - a) * (k / max(1, n - 1))
        return "#%02X%02X%02X" % tuple(int(round(v)) for v in c)

    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    others = [t for t in THRESHOLDS if t != TAU_REC]
    labels = []
    for k, tau in enumerate(others):
        col = ramp(k, len(others))
        y = np.array(hr[tau]) * 100
        ok = np.array(fh[tau]) <= FALSE_HIT_LIMIT
        ax.plot(CACHE_SIZES, y, color=col, lw=1.2, zorder=2)
        ax.scatter(np.array(CACHE_SIZES)[ok], y[ok], s=16, color=col, zorder=3)
        ax.scatter(np.array(CACHE_SIZES)[~ok], y[~ok], s=16, facecolor="white", edgecolor=col, lw=1.0, zorder=3)
        labels.append((y[-1], f"τ {tau:.2f}", col, "normal"))
    y = np.array(hr[TAU_REC]) * 100
    ok = np.array(fh[TAU_REC]) <= FALSE_HIT_LIMIT
    ax.plot(CACHE_SIZES, y, color=PALETTE["red"], lw=2.6, zorder=4)
    ax.scatter(np.array(CACHE_SIZES)[ok], y[ok], s=26, color=PALETTE["red"], zorder=5)
    ax.scatter(np.array(CACHE_SIZES)[~ok], y[~ok], s=26, facecolor="white", edgecolor=PALETTE["red"], zorder=5)
    labels.append((y[-1], f"τ {TAU_REC:.2f}", PALETTE["red"], "bold"))
    ye = np.array(ex_hr) * 100
    ax.plot(CACHE_SIZES, ye, color=PALETTE["ink"], lw=1.4, ls="--", zorder=3)
    labels.append((ye[-1], "exact text", PALETTE["ink"], "normal"))
    ymax = max(max(v) for v in hr.values()) * 100
    gap = ymax * 0.05
    placed = []
    for yy, txt, col, wt in sorted(labels, key=lambda z: z[0]):
        yy2 = yy if not placed else max(yy, placed[-1] + gap)
        placed.append(yy2)
        ax.text(CACHE_SIZES[-1] * 1.12, yy2, txt, va="center", fontsize=8.5, color=col, fontweight=wt)
    yr = rec["hit_rate"] * 100
    ax.scatter([C_REC], [yr], s=120, facecolor="none", edgecolor=PALETTE["red"], lw=2, zorder=6)
    ax.annotate(f"Recommended: {C_REC:,} entries, τ = {TAU_REC:.2f}\n"
                f"{yr:.1f} % answered at the edge, {rec['false_hit_rate'] * 100:.2f} % wrong",
                xy=(C_REC, yr), xytext=(58, ymax * 0.97), fontsize=9, color=PALETTE["red_dark"], va="top",
                arrowprops=dict(arrowstyle="->", color=PALETTE["red_dark"], lw=1.0))
    ax.set_xscale("log")
    ax.set_xticks(CACHE_SIZES)
    ax.set_xticklabels([f"{c:,}" for c in CACHE_SIZES])
    ax.minorticks_off()
    ax.set_xlim(CACHE_SIZES[0] * 0.85, CACHE_SIZES[-1] * 1.6)
    ax.set_ylim(0, max(ymax * 1.08, placed[-1] + gap))
    ax.set_xlabel("Cache size (cached questions, LRU)")
    ax.set_ylabel("Questions answered from cache (%)")
    ax.set_title("Edge cache hit rate vs cache size", loc="left")
    fig.text(0.01, -0.05, "Plain LRU cache, synthetic traffic: 60,000 questions, first 10,000 = warm-up. Lines = "
             "TF-IDF similarity threshold τ.\nFilled marker = wrong answers ≤ 1 % of questions; hollow = above 1 %.",
             fontsize=8, color=PALETTE["slate"], va="top")
    savefig(fig, "s8_hit_rate_vs_size")
    plt.close(fig)

    X_FLOOR = 0.01  # % - points with fewer wrong answers are drawn on the floor of the log axis
    fig, ax = plt.subplots(figsize=(7.5, 4.0))
    curves = [("ideal_filter_base", PALETTE["grey1"], 1.3, "--", "Idealised filter (upper bound)"),
              ("guarded_base", PALETTE["ink"], 1.6, "-", "Personal-details guard"),
              ("plain_base", PALETTE["red"], 2.4, "-", "Plain LRU (recommended)")]
    tradeoff_series = []
    for gname, col, lw, ls, name in curves:
        o = optima[gname]
        if o is None:
            continue
        c_sz = o["cache_size"]
        h_g, f_g = series(gname, "hit_rate"), series(gname, "false_hit_rate")
        xs = [f_g[t][CACHE_SIZES.index(c_sz)] * 100 for t in THRESHOLDS]
        ys = [h_g[t][CACHE_SIZES.index(c_sz)] * 100 for t in THRESHOLDS]
        ax.plot([max(v, X_FLOOR) for v in xs], ys, color=col, lw=lw, ls=ls, marker="o", ms=4 if lw > 2 else 3,
                zorder=4 if gname == "plain_base" else 3, label=f"{name}, {c_sz:,} entries")
        xo = max(o["false_hit_rate"] * 100, X_FLOOR)
        ax.scatter([xo], [o["hit_rate"] * 100], s=130, facecolor="none", edgecolor=col, lw=2, zorder=6)
        tradeoff_series.append({"grid": gname, "name": name, "cache_size": c_sz, "highlight": gname == "plain_base",
                                "false_hit_rate_pct": [round(v, 4) for v in xs], "hit_rate_pct": [round(v, 3) for v in ys],
                                "optimum": {"threshold": o["threshold"], "hit_rate_pct": round(o["hit_rate"] * 100, 2),
                                            "false_hit_rate_pct": round(o["false_hit_rate"] * 100, 3)}})
        if gname == "plain_base":
            for t, xx, yy in zip(THRESHOLDS, xs, ys):
                ax.annotate(f"{t:.2f}", (max(xx, X_FLOOR), yy), xytext=(6, -3), textcoords="offset points",
                            fontsize=7.5, ha="left", va="top", color=PALETTE["red_dark"],
                            fontweight="bold" if t == TAU_REC else "normal", zorder=7)
    ax.axvline(FALSE_HIT_LIMIT * 100, color=PALETTE["fail"], ls="-", lw=1.1, alpha=0.85, zorder=1)
    ax.text(FALSE_HIT_LIMIT * 100 * 1.08, 2, "1 % wrong-answer limit", color=PALETTE["fail"], fontsize=8.5,
            va="bottom")
    ax.set_xscale("log")
    ax.set_xlim(X_FLOOR * 0.7, 60)
    ax.set_xticks([0.01, 0.1, 1, 10])
    ax.set_xticklabels(["≤0.01", "0.1", "1", "10"])
    ax.minorticks_off()
    ax.set_ylim(0, 100)
    ax.set_xlabel("Wrong cached answers (% of all questions, log scale)")
    ax.set_ylabel("Questions answered from cache (%)")
    ax.set_title("Threshold trade-off: more hits vs more wrong answers", loc="left")
    ax.legend(loc="upper left", fontsize=8.5)
    fig.text(0.01, -0.05, "Each point = one threshold τ (red labels; 0.95 left/bottom to 0.55 right/top), each curve at "
             "its own best cache size; circles = best setting within the 1 % limit.\nSynthetic traffic, measured after "
             "warm-up.", fontsize=8, color=PALETTE["slate"], va="top")
    savefig(fig, "s8_threshold_tradeoff")
    plt.close(fig)

    # ---------------------------------------------------------------- payload
    uniq_base = len(set(tr["u"]))
    tmpl_counts = [len(x["templates_en"]) + len(x["templates_ru"]) for x in intents]
    gain_pp = (rec["hit_rate"] - float(exact_rec.hit_rate)) * 100
    loose = sem[(sem.cache_size == C_REC) & (sem.threshold == THRESHOLDS[1])].iloc[0]
    sens_d = {r_["scenario"]: r_ for r_ in sens_rows}
    calls_avoided_day = rec["hit_rate"] * q_per_day
    og, oi, o0 = optima["guarded_base"], optima["ideal_filter_base"], optima["plain_no_one_off"]

    def opt_txt(o):
        return (f"{o['cache_size']:,} entries, τ {o['threshold']:.2f}: {o['hit_rate'] * 100:.1f} % hits, "
                f"{o['false_hit_rate'] * 100:.2f} % wrong") if o else "no setting meets the 1 % limit"

    at_edge_of_grid = C_REC == max(CACHE_SIZES)
    tuned_txt = (f"; matching the curated pack at its own threshold ({tuned_pack['pack_threshold']:.2f}, same 1 % "
                 f"rule) raises this to {tuned_pack['answered_correct'] * 100:.1f} %"
                 if tuned_pack and tuned_pack["pack_threshold"] != TAU_REC else "")
    key_findings = [
        f"Plain LRU edge cache (task setting): best within the 1 % wrong-answer limit is {C_REC:,} cached questions "
        f"at TF-IDF threshold {TAU_REC:.2f}, answering {rec['hit_rate'] * 100:.1f} % of questions at the edge "
        f"(±{1.96 * se_hit * 100:.1f} pp) with {rec['false_hit_rate'] * 100:.2f} % wrong cached answers"
        + (" (largest size tested; hits were still rising)." if at_edge_of_grid else "."),
        f"Semantic matching adds {gain_pp:.1f} percentage points over a plain exact-text cache of the same size "
        f"({float(exact_rec.hit_rate) * 100:.1f} %); at τ = {THRESHOLDS[1]:.2f} it would answer "
        f"{loose.hit_rate * 100:.1f} % but {loose.false_hit_rate * 100:.1f} % of all questions would get a wrong answer.",
        f"Wrong answers come mainly from look-alike personal questions ({false_from_one_off_mid * 100:.0f} % of wrong "
        f"hits at τ = {mid_tau:.2f}): a simple rule that sends questions with digits or dates past the cache "
        f"reaches {opt_txt(og)}; an idealised filter would reach {opt_txt(oi)}.",
        f"On FAQ-only traffic (no personal questions) plain LRU reaches {opt_txt(o0)} - the hit rate depends "
        f"strongly on how repetitive real questions are.",
        f"In a WAN outage the edge can still answer {outage_answerable * 100:.1f} % of questions correctly "
        f"(frozen cache alone {out_plain['cache_only']['answered_correct'] * 100:.1f} %, 40-intent offline FAQ pack "
        f"alone {out_plain['offline_pack_only']['answered_correct'] * 100:.1f} %) and "
        f"{out_plain['cache_plus_pack']['answered_wrong'] * 100:.1f} % would get a wrong answer{tuned_txt}.",
        f"Median cache lookup on the laptop is {lat_rec['median_ms']:.2f} ms (p95 {lat_rec['p95_ms']:.2f} ms) at "
        f"{C_REC:,} entries - a tiny part of the 0.3 s cached-answer target.",
    ]
    limitations = [
        "TF-IDF similarity is lexical: it misses paraphrases that share few words (for example English vs Roman "
        "Urdu versions of one question) and cannot tell that two questions differ only in a date or number, so a "
        "multilingual embedding model with an entity check would probably do better - not tested here.",
        "Questions come from templates, slot synonyms and synthetic typing noise; real questions are more varied, so "
        "hit rates are likely optimistic. Personal questions have only two wordings per situation (FAQ intents have "
        "8-12), and counting every match between two different personal questions as wrong is deliberately "
        "conservative.",
        f"Popularity is stationary (Zipf s = {BASE_ZIPF_S}) and cached answers never go stale; real traffic shifts "
        "with the academic calendar, and cached answers must be invalidated when a policy or date changes.",
        f"The {BASE_ONE_OFF * 100:.0f} % one-off share and the {ONE_OFF_NO_SPECIFICS_SHARE * 100:.0f} % share of "
        "personal questions "
        "without digits or dates are assumptions without measured data. The one-off generator was revised once, "
        "before these final runs: a first version (one wording per situation, details always present) gave 23.6 % "
        "hits at τ 0.95 with 2,000 entries and was judged less varied than the FAQ questions.",
        "Latency is measured on a MacBook Air M2 laptop with Python and scikit-learn brute-force search (network "
        "excluded); the campus edge server, other load and a vector index would give different numbers.",
    ]
    compact = {g: df[df.matcher == "tfidf_semantic"][["cache_size", "threshold", "hit_rate", "correct_hit_rate",
                                                       "false_hit_rate", "bypass_share"]].to_dict(orient="records")
               for g, df in grids.items() if g != "plain_base"}
    exact_tbl = {g: df[df.matcher == "exact_text"][["cache_size", "hit_rate", "false_hit_rate", "bypass_share"]]
                 .to_dict(orient="records") for g, df in grids.items()}

    payload = {
        "title": "S8 - Semantic answer cache for TUF Assist at the campus edge",
        "question": ("How large should the campus-edge answer cache be and which similarity threshold should it use "
                     "to answer as many questions as possible locally while keeping wrong cached answers at or below "
                     "1 % of questions - and what share of questions can the edge still answer during a WAN outage?"),
        "setup": {
            "data": "synthetic only - generated FAQ intents, paraphrases, typing noise and one-off personal questions",
            "faq_space": {"n_intents": n_int, "templates_total": n_tmpl,
                          "templates_per_intent": {"min": int(min(tmpl_counts)), "mean": float(np.mean(tmpl_counts)),
                                                   "max": int(max(tmpl_counts))},
                          "categories": faq_doc["categories"], "file": "data/faq_intents.json"},
            "traffic": {"n_questions": N_QUESTIONS, "warmup_questions_excluded": WARMUP,
                        "zipf_s": BASE_ZIPF_S, "one_off_share": BASE_ONE_OFF,
                        "equivalent_normal_weekdays": round(N_QUESTIONS / q_per_day, 2)},
            "similarity": {"method": "scikit-learn TfidfVectorizer: word 1-2 grams + char_wb 3-5 grams (min_df 2), "
                                     "each block L2-normalised, cosine = 0.5 word + 0.5 char",
                           "idf_fitted_on": f"{HISTORY_N:,}-question history sample (separate random streams)",
                           "n_features": emb.n_features},
            "cache_policy": ("LRU keyed by normalised question text, storing the answer id. Lookup = best cached "
                             "cosine >= threshold. Hit: return that answer id and refresh its recency (new text not "
                             "inserted). Miss: cloud RAG answer assumed correct; text inserted, LRU evicted if full."),
            "policies": POLICIES,
            "headline": "plain LRU on base traffic (task-literal); other policies / traffic are reported separately",
            "metric_definitions": {"hit_rate": "hits / all questions after warm-up",
                                   "false_hit_rate": "hits with a different answer id / all questions after warm-up "
                                                     "(the 1 % rule uses this)",
                                   "false_share_of_hits": "false hits / hits",
                                   "bypass_share": "questions sent past the cache by the guard / all questions "
                                                   "(they count as misses)"},
            "grid": {"cache_sizes": CACHE_SIZES, "thresholds": THRESHOLDS},
            "selection_rule": ("maximise hit rate subject to false_hit_rate <= 1 %; ties: lower false-hit rate, then "
                               "smaller cache, then higher threshold"),
            "assumptions_used": {
                "students": A["scenario"]["students"],
                "questions_per_student_per_weekday": A["chatbot_traffic"]["questions_per_student_per_weekday"],
                "exam_week_factor": A["chatbot_traffic"]["exam_week_factor"],
                "wan_outages_per_month": A["network"]["wan_outages_per_month"],
                "wan_outage_duration_min": A["network"]["wan_outage_duration_min"],
                "semantic_cache_hit_rate_placeholder": placeholder_hit,
            },
            "extra_assumptions": [
                {"name": "zipf_s", "value": BASE_ZIPF_S, "status": "assumption",
                 "note": "task range 1.0-1.2; 1.0 and 1.2 run as sensitivity"},
                {"name": "one_off_share", "value": BASE_ONE_OFF, "status": "assumption",
                 "note": "share of personal / case-specific questions that need their own answer (80/20-style "
                         "helpdesk heuristic); 0 % and 40 % run as sensitivity"},
                {"name": "one_off_no_specifics_share", "value": ONE_OFF_NO_SPECIFICS_SHARE, "status": "assumption",
                 "note": "personal questions without any digit or date; sets how many the guard can catch"},
                {"name": "one_off_detail_and_clause_probabilities",
                 "value": {"detail": ONE_OFF_SPECIFIC_SLOT_P, "extra_clause": ONE_OFF_EXTRA_P},
                 "status": "assumption"},
                {"name": "roman_urdu_share", "value": ROMAN_URDU_SHARE, "status": "assumption"},
                {"name": "popularity_tiers", "value": "Zipf ranks follow a coarse topic tier (fees, exams, LMS "
                 "first), random order inside a tier", "status": "assumption"},
                {"name": "phrasing_skew", "value": {"template": TEMPLATE_SKEW, "slot": SLOT_SKEW},
                 "status": "assumption", "note": "k-th phrasing used ~ 1/k^skew"},
                {"name": "typing_noise", "value": NOISE, "status": "assumption"},
                {"name": "word_char_weight", "value": WORD_WEIGHT, "status": "assumption"},
                {"name": "history_sample", "value": HISTORY_N, "status": "assumption",
                 "note": "fits the IDF and picks the 40-intent offline pack (top-40 by frequency)"},
                {"name": "outage_windows", "value": OUTAGE_WINDOWS, "status": "assumption",
                 "note": "counterfactual windows after warm-up; length = lognormal duration from assumptions.json "
                         f"x {q_per_min:.1f} questions/min (24-h average of a normal weekday)"},
                {"name": "offline_pack_phrasings", "value": "all templates of each pack intent in canonical wording",
                 "status": "assumption"},
            ],
            "scenarios": [{"name": n, "zipf_s": s, "one_off_share": p, "description": d} for n, s, p, d in SCENARIOS],
            "machine": machine_info(),
        },
        "results": {
            "recommended_hit_rate": rec["hit_rate"],
            "outage_answerable_fraction": outage_answerable,
            "recommended": {"policy": "plain", "traffic": "base", **rec,
                            "hit_rate_ci95_halfwidth_batch_means": 1.96 * se_hit,
                            "false_hit_rate_ci95_halfwidth_batch_means": 1.96 * se_fhr,
                            "exact_text_cache_hit_rate_same_size": float(exact_rec.hit_rate),
                            "semantic_gain_pp_vs_exact_text": gain_pp,
                            "false_hits_from_one_off_questions_share": false_from_one_off,
                            "llm_calls_avoided_per_normal_weekday": calls_avoided_day,
                            "llm_calls_avoided_per_exam_week_day": calls_avoided_day * exam_factor},
            "optima": optima,
            "false_hits_from_one_off_questions_share_at_tau_0_80": false_from_one_off_mid,
            "grid": sem.to_dict(orient="records"),
            "other_grids": compact,
            "exact_text_baseline": exact_tbl,
            "guard": guard_stats,
            "sensitivity": sens.to_dict(orient="records"),
            "recommended_at_largest_grid_size": at_edge_of_grid,
            "outage": {"windows": OUTAGE_WINDOWS, "plain": out_plain, "guarded": out_guard,
                       "offline_pack_only_by_threshold": pack_by_tau,
                       "plain_cache_with_pack_threshold_sweep": pack_sweep,
                       "plain_cache_with_tuned_pack_threshold": tuned_pack,
                       "tuned_pack_note": "secondary variant: cache keeps its threshold, the curated pack uses its "
                                          "own threshold chosen by the same rule (max correct, wrong <= 1 %) on the "
                                          "same outage windows (in-sample choice)",
                       "offline_pack_intents_share_of_traffic_upper_bound": pack_traffic_share,
                       "expected_outage_questions_per_month": outage_q_month,
                       "expected_unanswered_questions_per_month": outage_q_month * (1 - outage_answerable),
                       "rule": "same TF-IDF matcher and threshold; frozen cache (no inserts); best of cache and "
                               "pack; counted correct only if the answer id matches"},
            "latency": {"label": "measured on a MacBook Air M2 laptop (local); network excluded",
                        "path": "raw text -> normalise -> exact-key check -> TF-IDF transform -> sparse dot with all "
                                "cached vectors -> argmax",
                        "recommended_size": {"cache_size": C_REC, **lat_rec},
                        "by_size": lat.to_dict(orient="records")},
            "traffic_stats": {"unique_texts_base": uniq_base, "exact_repeat_share_base": 1 - uniq_base / N_QUESTIONS,
                              "unique_texts_all_scenarios": n_u,
                              "one_off_share_realised": float(np.mean(tr["is_one"])),
                              "distinct_one_off_core_questions": len(core_id),
                              "top10_intents_share_of_faq_traffic": float(zipf_base[:10].sum()),
                              "ambiguous_faq_text_collisions": collide},
            "validation": {"neighbour_lists_vs_sklearn_max_abs_error": max_err, "rows_checked": 200,
                           "brute_force_replay_questions": v_n, "brute_force_replay_mismatches": mism,
                           "pair_search": pair_info},
            "runtime_s": round(time.perf_counter() - T0, 1),
        },
        "chart_data": {
            "hit_rate_vs_size": {
                "policy": "plain", "x_label": "Cache size (cached questions)",
                "y_label": "Questions answered from cache (%)", "categories": CACHE_SIZES,
                "series": [{"name": f"τ = {t:.2f}", "threshold": t,
                            "hit_rate_pct": [round(v * 100, 2) for v in hr[t]],
                            "false_hit_rate_pct": [round(v * 100, 3) for v in fh[t]],
                            "meets_1pct_limit": [bool(v <= FALSE_HIT_LIMIT) for v in fh[t]],
                            "highlight": t == TAU_REC} for t in THRESHOLDS],
                "exact_text_baseline": {"name": "Exact-text cache", "hit_rate_pct": [round(v * 100, 2) for v in ex_hr]},
                "recommended": {"cache_size": C_REC, "threshold": TAU_REC,
                                "hit_rate_pct": round(rec["hit_rate"] * 100, 2),
                                "false_hit_rate_pct": round(rec["false_hit_rate"] * 100, 3)}},
            "threshold_tradeoff": {
                "x_label": "Wrong cached answers (% of questions)", "y_label": "Questions answered from cache (%)",
                "x_scale": "log (values below 0.01 % drawn at 0.01 %)", "limit_pct": FALSE_HIT_LIMIT * 100,
                "thresholds": THRESHOLDS, "series": tradeoff_series},
            "outage_coverage": {"policy": "plain", "categories": ["Frozen cache only", "Offline FAQ pack only",
                                                                  "Cache + FAQ pack"],
                                "answered_correct_pct": [round(out_plain[k]["answered_correct"] * 100, 2)
                                                         for k in ("cache_only", "offline_pack_only", "cache_plus_pack")],
                                "answered_wrong_pct": [round(out_plain[k]["answered_wrong"] * 100, 2)
                                                       for k in ("cache_only", "offline_pack_only", "cache_plus_pack")],
                                "unanswered_pct": [round(out_plain[k]["unanswered"] * 100, 2)
                                                   for k in ("cache_only", "offline_pack_only", "cache_plus_pack")],
                                "secondary_cache_plus_pack_tuned_pack_threshold": (
                                    {"pack_threshold": tuned_pack["pack_threshold"],
                                     "answered_correct_pct": round(tuned_pack["answered_correct"] * 100, 2),
                                     "answered_wrong_pct": round(tuned_pack["answered_wrong"] * 100, 2),
                                     "unanswered_pct": round(tuned_pack["unanswered"] * 100, 2)}
                                    if tuned_pack else None)},
            "latency_vs_size": {"categories": CACHE_SIZES, "median_ms": [round(v, 4) for v in lat.median_ms],
                                "p95_ms": [round(v, 4) for v in lat.p95_ms]},
            "sensitivity": {"categories": [r_["description"] for r_ in sens_rows],
                            "hit_rate_pct": [round(r_["hit_rate"] * 100, 2) for r_ in sens_rows],
                            "false_hit_rate_pct": [round(r_["false_hit_rate"] * 100, 3) for r_ in sens_rows]},
            "optima": {"categories": ["Plain LRU (recommended)", "Personal-details guard", "Idealised filter",
                                      "Plain LRU, FAQ-only traffic"],
                       "hit_rate_pct": [round(o["hit_rate"] * 100, 2) if o else None for o in (rec, og, oi, o0)],
                       "false_hit_rate_pct": [round(o["false_hit_rate"] * 100, 3) if o else None
                                              for o in (rec, og, oi, o0)],
                       "cache_size": [o["cache_size"] if o else None for o in (rec, og, oi, o0)],
                       "threshold": [o["threshold"] if o else None for o in (rec, og, oi, o0)]},
        },
        "figures": ["s8_hit_rate_vs_size", "s8_threshold_tradeoff"],
        "tables": ["s8_grid", "s8_sensitivity", "s8_latency", "s8_outage"],
        "key_findings": key_findings,
        "limitations": limitations,
        "labels": {
            "measured_on_laptop": ["lookup latency (median / p95 ms) - measured on a MacBook Air M2 laptop (local)",
                                   "script runtime"],
            "computed_on_synthetic_data": ["TF-IDF cosine similarities (real scikit-learn computation)",
                                           "hit, correct-hit, false-hit and bypass rates from the LRU simulation",
                                           "outage answerable fractions"],
            "modelled_assumption": ["traffic volume (12,000 students x 0.6 questions/day)", "Zipf popularity",
                                    "one-off share and share without digits/dates", "Roman Urdu share and typing noise",
                                    "WAN outage count and duration (assumptions.json)",
                                    "LLM calls avoided per day (hit rate x modelled traffic)"],
            "prices": "none used in S8",
        },
    }
    payload = clean_json(payload)
    json.dumps(payload, allow_nan=False)        # strict-JSON check (no NaN / Infinity anywhere)
    out_path = save_result(KEY, payload)
    log(f"saved {out_path.name}; total runtime {time.perf_counter() - T0:.1f}s")


if __name__ == "__main__":
    main()
