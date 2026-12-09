"""Generate 10 synthetic insurance policies (PDF + DOCX) and an index CSV. All data is fake."""
import csv, os
from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

OUT = "sample_policies"
os.makedirs(OUT, exist_ok=True)

CLAUSES = {
 "Term Life": ["Death benefit: the full Sum Assured is paid to the nominee on death during the policy term.",
   "Exclusions: suicide within the first 12 months, death due to war, or hazardous activities not disclosed.",
   "Free-look period: 30 days from receipt of the policy document.",
   "Claim procedure: intimate the insurer within 30 days and submit the claim form, death certificate and policy document."],
 "Endowment": ["Maturity benefit: Sum Assured plus accrued bonus is paid at maturity.",
   "Death benefit: Sum Assured plus bonus is paid to the nominee.",
   "Surrender: allowed after 3 full years of premium payment; surrender value is as per the policy schedule.",
   "Lapse: if premium is not paid within the grace period the policy lapses and can be revived within 2 years."],
 "Health": ["Cover: in-patient hospitalisation, day-care procedures, pre-hospitalisation 30 days, post-hospitalisation 60 days.",
   "Waiting periods: 30 days initial; 24 months for pre-existing diseases; 24 months for listed procedures.",
   "Exclusions: cosmetic surgery, dental treatment unless due to accident, infertility treatment, war and nuclear risks.",
   "Maternity: covered after a 24 month waiting period up to INR 50,000 per delivery (floater plans only).",
   "Cashless: available at network hospitals with pre-authorisation. Co-payment: 10 percent for insured aged 60 and above."],
 "Motor": ["Cover: own damage, third-party liability and personal accident for owner-driver.",
   "No-claim bonus: 20 percent after a claim-free year, up to 50 percent.",
   "Exclusions: drunk driving, driving without a valid licence, consequential loss, wear and tear.",
   "Claim procedure: inform the insurer within 48 hours and file an FIR for theft or third-party injury."],
 "Money Back": ["Survival benefit: 15 percent of Sum Assured at the end of years 5, 10, 15 and 20.",
   "Death benefit: full Sum Assured regardless of survival benefits already paid.",
   "Loan: available up to 80 percent of surrender value after 3 years."],
 "Pension": ["Annuity: monthly pension begins after the vesting date as per the chosen option.",
   "Death benefit: return of purchase price to the nominee before vesting.",
   "Free-look period: 30 days from receipt of the policy document."],
}

P = [
 ("SLI-2021-000101","Ravi Kumar Reddy","14-03-1985","9000000011","Term Life","Secure Term Plus","01-04-2021","31-03-2041",10000000,18500,"Annual","01-04-2027",30,"In Force","pdf"),
 ("HLT-2025-000102","Ananya Sharma","22-07-1992","9000000022","Health","Family Shield Floater","20-12-2025","19-12-2026",1000000,21400,"Annual","20-12-2026",30,"In Force","docx"),
 ("MTR-2025-000103","Mohammed Irfan Khan","05-11-1988","9000000033","Motor","Car Comprehensive","15-06-2025","14-06-2026",650000,14250,"Annual","15-06-2026",15,"Expired","pdf"),
 ("SLI-2018-000104","Lakshmi Narayanan","30-01-1975","9000000044","Endowment","Endowment Gold","01-08-2018","31-07-2038",2500000,112000,"Annual","01-08-2026",30,"Lapsed","docx"),
 ("HLT-2024-000105","Priya Menon","11-09-1990","9000000055","Health","Individual Care Plan","12-12-2024","11-12-2027",500000,6300,"Quarterly","01-12-2026",30,"In Force","pdf"),
 ("HLT-2022-000106","Ravi Kumar Reddy","14-03-1985","9000000011","Health","Individual Care Plan","01-02-2022","31-01-2027",500000,1350,"Monthly","01-01-2027",15,"In Force","docx"),
 ("SLI-2020-000107","Suresh Babu","09-05-1980","9000000077","Money Back","Money Back 25","10-03-2020","09-03-2045",5000000,62000,"Half-Yearly","10-03-2027",30,"In Force","pdf"),
 ("SLI-2023-000108","Ananya Sharma","03-02-1998","9000000088","Term Life","Secure Term Plus","01-09-2023","31-08-2053",7500000,9200,"Annual","01-09-2027",30,"In Force","docx"),
 ("MTR-2026-000109","Kavita Deshpande","17-12-1995","9000000099","Motor","Two-Wheeler Comprehensive","01-08-2026","31-07-2027",85000,2150,"Annual","01-08-2027",15,"In Force","pdf"),
 ("SLI-2019-000110","Venkata Subbarao Gollapudi","25-06-1968","9000000110","Pension","Golden Years Pension","15-01-2019","14-01-2034",3000000,150000,"Annual","15-01-2027",30,"In Force","docx"),
]

def inr(n): 
    s = f"{n:,}"
    return s

rows = []
for p in P:
    (no,name,dob,mob,typ,plan,st,en,sa,prem,fr,due,gr,stat,fmt) = p
    sa_label = "IDV" if typ == "Motor" else "Sum Assured"
    fields = [("Policy Number",no),("Policy Holder Name",name),("Date of Birth",dob),
      ("Registered Mobile",mob),("Policy Type",typ),("Plan Name",plan),("Policy Start Date",st),
      ("Policy "+("Maturity" if typ in ("Endowment","Money Back","Pension") else "Expiry")+" Date",en),
      (sa_label,"INR "+inr(sa)),("Premium Amount","INR "+inr(prem)),("Premium Frequency",fr),
      ("Next Premium Due Date",due),("Grace Period",f"{gr} days"),("Policy Status",stat)]
    clauses = CLAUSES[typ]
    fname = f"{no}_{name.split()[0]}.{fmt}"
    if fmt == "pdf":
        doc = SimpleDocTemplate(os.path.join(OUT,fname), pagesize=A4)
        ss = getSampleStyleSheet(); el = [Paragraph("POLICY SCHEDULE (SAMPLE - FAKE DATA)", ss["Title"]), Spacer(1,12)]
        for k,v in fields: el.append(Paragraph(f"{k}: {v}", ss["BodyText"]))
        el += [Spacer(1,14), Paragraph("Terms and Conditions", ss["Heading2"])]
        el += [Paragraph(c, ss["BodyText"]) for c in clauses]
        doc.build(el)
    else:
        d = Document(); d.add_heading("POLICY SCHEDULE (SAMPLE - FAKE DATA)", 1)
        t = d.add_table(rows=0, cols=2); t.style = "Table Grid"
        for k,v in fields:
            c = t.add_row().cells; c[0].text = k; c[1].text = v
        d.add_heading("Terms and Conditions", 2)
        for c in clauses: d.add_paragraph(c)
        d.save(os.path.join(OUT,fname))
    rows.append([fname,no,name,dob,mob[-4:],typ,plan,st,en,sa,prem,fr,due,gr,stat])

with open("sample_policies_index.csv","w",newline="") as f:
    w = csv.writer(f)
    w.writerow(["file","policy_no","holder","dob","mobile_last4","type","plan","start","end","sum_assured","premium","frequency","next_due","grace_days","doc_status"])
    w.writerows(rows)
print("generated", len(rows))
