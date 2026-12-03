"""
ai_health_advisor.py - AI Clinical Insights & Interactive Patient Q&A for MediTrust Health Manager
Powered by Google Gemini 2.5 Flash
"""

import os
import re
import json
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

try:
    from google import genai
    from google.genai import types
    GENAI_AVAILABLE = True
except ImportError:
    GENAI_AVAILABLE = False


def _get_genai_client():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or not GENAI_AVAILABLE:
        return None
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=25000),
    )


def format_category_name(category):
    names = {
        "blood_pressure": "Blood Pressure",
        "blood_sugar": "Blood Sugar / Glycemic Control",
        "heart_rate": "Heart Rate / Pulse",
        "weight": "Body Weight & Composition",
        "sleep": "Sleep Duration & Efficiency",
        "sleep_duration": "Sleep Duration & Efficiency",
        "temperature": "Body Temperature",
    }
    return names.get(category, category.replace("_", " ").title())


def _rule_based_fallback_insight(category, latest, history):
    """
    Intelligent clinical fallback when Gemini API key is missing or offline.
    Provides 5-6 focused, high-impact bullet points covering clinical findings,
    tailored dietary/hydration actions, and doctor consultation guidance.
    """
    cat = category.lower()
    hist_count = len(history) if history else 0

    if "pressure" in cat:
        sys_val = latest.get("value", 120)
        dia_val = latest.get("secondary_value", 80)
        status = "Normal / Optimal"
        if sys_val >= 140 or dia_val >= 90:
            status = "Stage 2 Hypertension"
        elif sys_val >= 130 or dia_val >= 80:
            status = "Stage 1 Hypertension"
        elif sys_val >= 120 and dia_val < 80:
            status = "Elevated"

        return (
            f"• Current Reading & Classification: Your latest blood pressure of {sys_val}/{dia_val} mmHg is classified in the {status} range under standard American Heart Association (AHA) criteria.\n"
            f"• Longitudinal Trend: Evaluated across your {hist_count} previous record(s), this indicates your current resting arterial resistance and vascular baseline.\n"
            f"• Physiological Impact: Blood pressure in this tier reflects the hydrostatic force exerted against your arterial walls during heart contraction and relaxation.\n"
            f"• Key Contributing Factors: Daily fluctuations are heavily influenced by sodium consumption, hydration status, acute mental stress, caffeine, and restorative sleep quality.\n"
            f"• Actionable Diet & Lifestyle Plan: Drink at least 2 to 2.5 liters of plain water daily; increase potassium-rich whole foods (spinach, bananas, avocados); cut dietary sodium below 2,000 mg/day; and take a 15-minute gentle walk after meals.\n"
            f"• Clinical Doctor Advisory: If you feel dizziness, lightheadedness, headache, or if readings remain consistently elevated above 135/85 mmHg, consult your doctor promptly for clinical evaluation."
        )

    elif "sugar" in cat:
        val = latest.get("value", 100)
        unit = latest.get("unit", "mg/dL")
        m_type = latest.get("measurement_type", "blood_sugar")
        m_label = m_type.replace("_", " ").title()
        
        status = "Normal"
        if "fasting" in m_type.lower():
            if val >= 126:
                status = "Elevated (Diabetic range threshold)"
            elif val >= 100:
                status = "Mildly Elevated (Pre-diabetes range)"
        else:
            if val >= 200:
                status = "Significantly Elevated"
            elif val >= 140:
                status = "Elevated (Impaired glucose tolerance range)"

        return (
            f"• Current Reading & Tier: Your latest blood sugar entry is {val} {unit} ({m_label}), falling into the {status} category under American Diabetes Association (ADA) guidelines.\n"
            f"• Glycemic Pattern: Compared against your past {hist_count} recorded glucose session(s), this reading highlights your ongoing carbohydrate metabolism and insulin sensitivity.\n"
            f"• Metabolic Significance: Blood glucose levels reflect the efficiency with which dietary carbohydrates are cleared from the vascular system and stored in tissue.\n"
            f"• Potential Everyday Triggers: Acute spikes or dips are commonly driven by meal carbohydrate density, meal timing, hydration, physical activity levels, and emotional stress.\n"
            f"• Actionable Diet & Nutrition Steps: Prioritize high-fiber vegetables, lean proteins, and complex whole grains; stay well hydrated with water or unsweetened herbal tea; avoid refined sugary beverages and processed snacks; and engage in light physical movement post-meals.\n"
            f"• Medical Consultation Guidance: If your readings are consistently higher or lower than usual, or if you experience dizziness, excessive thirst, shakiness, or fatigue, contact your healthcare provider for clinical evaluation."
        )

    elif "heart" in cat:
        val = latest.get("value", 72)
        status = "Optimal Resting Range (60–100 BPM)" if 60 <= val <= 100 else ("Elevated (Tachycardia range)" if val > 100 else "Low (Bradycardia range)")
        return (
            f"• Current Pulse Reading: Your heart rate is logged at {val} BPM, which is in the {status} for resting adults.\n"
            f"• Chronological Baseline: Benchmarked with your past {hist_count} pulse reading(s), this measures your autonomic nervous balance and cardiovascular responsiveness.\n"
            f"• Cardiac Workload: Your resting pulse reflects the cardiac output required to oxygenate peripheral tissues at your current metabolic state.\n"
            f"• Common Influences: Pulse speed is frequently accelerated by dehydration, caffeine, recent physical movement, elevated body temperature, or acute stress.\n"
            f"• Lifestyle & Recovery Measures: Maintain steady hydration throughout the day; practice 5 minutes of rhythmic diaphragmatic breathing; and limit late-evening stimulant consumption.\n"
            f"• Doctor Advisory: If you experience dizziness, palpitations, chest tightness, or fluttering accompanied by unexpected rate jumps, consult your physician or seek urgent medical review."
        )

    elif "weight" in cat:
        val = latest.get("value", 70)
        unit = latest.get("unit", "kg")
        return (
            f"• Current Weight Log: Your weight is recorded at {val} {unit}.\n"
            f"• Historical Trajectory: Tracking across your previous {hist_count} measurement(s) provides visibility into your gradual metabolic balance and body composition.\n"
            f"• Fluid & Glycogen Dynamics: Daily variations of 0.5 to 1.5 kg are physiologically normal and predominantly driven by fluid retention, sodium levels, and digestive contents.\n"
            f"• Contributing Factors: Weekly trends reflect caloric equilibrium, dietary fiber, exercise frequency, and hormonal shifts.\n"
            f"• Sustainable Nutrition Habits: Emphasize adequate daily water intake, lean protein sources, colorful vegetables, and consistent portion sizes while reducing ultra-processed foods.\n"
            f"• Medical Guidance: Discuss rapid, unintentional weight changes or dietary concerns with your physician or a licensed clinical dietitian."
        )

    elif "sleep" in cat:
        duration = latest.get("value", 7.5)
        efficiency = latest.get("secondary_value", 85)
        return (
            f"• Sleep Summary: You logged {duration} hours of sleep with a calculated efficiency score of {efficiency}%.\n"
            f"• Trend & Continuity: Compared with your past {hist_count} sleep record(s), this reflects your overall circadian rhythm stability and nocturnal recovery.\n"
            f"• Neuro-Immune Significance: Sufficient restorative slow-wave sleep is essential for blood pressure regulation, immune cell renewal, and metabolic homeostasis.\n"
            f"• Sleep Disruption Triggers: Screen blue light before bed, late heavy dinners, alcohol, and irregular wake-times frequently impair deep sleep architecture.\n"
            f"• Sleep Hygiene Recommendations: Maintain a cool, quiet sleeping environment (around 18–20°C); avoid screens 45 minutes before bedtime; and enjoy warm chamomile or decaf tea in the evening.\n"
            f"• Clinical Advisory: If you suffer from persistent unrefreshing sleep, daytime dizziness, or frequent nighttime waking, consult your physician to screen for sleep disorders."
        )

    elif "temp" in cat:
        val = latest.get("value", 37.0)
        status = "Within Normal Physiological Range (36.5°C–37.5°C)" if 36.5 <= val <= 37.5 else ("Fever / Elevated Range" if val > 37.5 else "Low / Hypothermic Range")
        return (
            f"• Temperature Reading: Your body temperature is logged at {val} °C ({status}).\n"
            f"• Thermoregulatory Pattern: Evaluating this against your {hist_count} historical log(s) indicates your current systemic immune and thermoregulatory state.\n"
            f"• Immune Response: Shifts above baseline often reflect natural pyrogenic cytokine activity fighting active microbial exposure or inflammation.\n"
            f"• Contributing Triggers: Ambient room temperature, rigorous exercise, dehydration, and immune activation all influence core body warmth.\n"
            f"• Supportive Hydration & Care: Drink plenty of electrolyte fluids, rest in loose breathable clothing, and stay adequately hydrated with broths or lemon water.\n"
            f"• Clinical Advisory: If your temperature exceeds 38.5°C (101.3°F), persists for over 48 hours, or is accompanied by dizziness, chills, or stiffness, seek immediate medical attention."
        )

    return (
        f"• Logged Value: Your latest {format_category_name(category)} entry of {latest.get('value')} {latest.get('unit', '')} has been analyzed.\n"
        f"• Historical Record: Tracking this metric across your {hist_count} previous entries provides continuous visibility into your wellness.\n"
        f"• Clinical Meaning: Consistent baseline measurements help identify systemic shifts early before they manifest as chronic strain.\n"
        f"• Influencing Factors: Daily nutrition, hydration, sleep, and physical activity consistently modulate this reading.\n"
        f"• Action Plan: Focus on balanced hydration, nutrient-dense whole foods, regular physical movement, and restful sleep.\n"
        f"• Medical Guidance: Report any unusual deviations, dizziness, or concerning symptoms to your healthcare provider for evaluation."
    )


def generate_measurement_insight(category, latest_reading, history_readings):
    """
    Generates a structured, 5 to 6 bullet point clinical insight on trend, significance,
    physiological effects, severity, tailored diet/hydration plan, and medical doctor advisory
    using Gemini 2.5 Flash. Falls back gracefully if offline.
    """
    if not latest_reading:
        return "No measurement data available yet to generate clinical insights. Log your first reading above!"

    client = _get_genai_client()
    if not client:
        return _rule_based_fallback_insight(category, latest_reading, history_readings)

    category_name = format_category_name(category)

    # Format history as concise text for prompt
    hist_summary = []
    for r in (history_readings or [])[:10]:
        val = r.get("value")
        sec = r.get("secondary_value")
        unit = r.get("unit", "")
        val_str = f"{val}/{sec} {unit}" if sec is not None else f"{val} {unit}"
        rec = r.get("recorded_at", "Past")
        notes = f" (Notes: {r.get('context')})" if r.get("context") else ""
        hist_summary.append(f"- {rec}: {val_str}{notes}")

    hist_text = "\n".join(hist_summary) if hist_summary else "No earlier readings logged yet."

    cur_val = latest_reading.get("value")
    cur_sec = latest_reading.get("secondary_value")
    cur_unit = latest_reading.get("unit", "")
    cur_str = f"{cur_val}/{cur_sec} {cur_unit}" if cur_sec is not None else f"{cur_val} {cur_unit}"
    cur_date = latest_reading.get("recorded_at", "Current")
    cur_notes = latest_reading.get("context") or "None"

    prompt = f"""
You are an expert clinical health intelligence assistant for the MediTrust patient portal.
Analyze the patient's latest {category_name} measurement in the context of their historical readings.

Patient Measurement Details:
- Category: {category_name}
- Latest Reading: {cur_str} recorded at {cur_date}
- Context/Notes: {cur_notes}

Previous Historical Readings (chronological order):
{hist_text}

Task:
Produce a concise, highly informative clinical insight formatted as EXACTLY 5 to 6 bullet points (start each bullet with '• ').
Do NOT provide a solid paragraph. Focus only on 5 to 6 essential points without unnecessary fluff:
1. Current Reading & Clinical Tier: Classify the reading according to established medical reference standards (e.g., AHA, ADA, WHO) and compare to historical baseline.
2. Chronological Pattern: Highlight whether the trend is rising, falling, fluctuating, or well-controlled.
3. Physiological Significance: Explain what this measurement means for internal organ workload, vascular/metabolic strain, or systemic recovery.
4. Contributing Triggers: Mention everyday factors that may have influenced this reading (dietary sodium/sugar, hydration, stress, timing, sleep).
5. Actionable Diet & Lifestyle Plan: Detail specifically what the patient should do, what to eat, what to drink (e.g. hydration, specific foods/nutrients), and daily routine habits to maintain or improve this reading.
6. Clinical Doctor Advisory: Clearly advise the patient to consult a doctor if values remain persistently higher or lower than usual, or if they experience symptoms like dizziness, lightheadedness, or fatigue.

Formatting Rules:
- Output MUST be 5 to 6 bullet points, each on a new line starting with '• '.
- No conversational intro or outro.
- Clinically rigorous, empathetic, and actionable tone.
- Do NOT prescribe medications.
"""

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.3,
            ),
        )
        insight = response.text.strip()
        return insight if insight else _rule_based_fallback_insight(category, latest_reading, history_readings)
    except Exception:
        return _rule_based_fallback_insight(category, latest_reading, history_readings)
    finally:
        client.close()


def answer_followup_question(category, latest_reading, history_readings, previous_insight, question):
    """
    Answers a patient's interactive follow-up question regarding their health insight or reading.
    Specifically detects and prioritizes safety warnings if the patient mentions dizziness,
    lightheadedness, feeling faint, or values being much higher or lower than usual.
    """
    if not question or not question.strip():
        return "Please ask a question regarding your measurement or health trend."

    q_lower = question.lower()
    is_dizzy_or_abnormal = any(term in q_lower for term in [
        "dizzy", "dizziness", "lightheaded", "faint", "vertigo", "spinning",
        "higher", "lower", "spike", "drop", "abnormal", "unusual", "shaky",
        "weak", "chest", "headache", "blurred", "breath"
    ])

    client = _get_genai_client()
    category_name = format_category_name(category)

    cur_val = latest_reading.get("value") if latest_reading else "N/A"
    cur_sec = latest_reading.get("secondary_value") if latest_reading else None
    cur_unit = latest_reading.get("unit", "") if latest_reading else ""
    cur_str = f"{cur_val}/{cur_sec} {cur_unit}" if cur_sec is not None else f"{cur_val} {cur_unit}"

    # Dedicated emergency/safety response for dizziness or extreme values if offline or as prompt guidance
    dizziness_guidance = ""
    if is_dizzy_or_abnormal:
        dizziness_guidance = (
            "IMPORTANT SAFETY GUIDANCE: The patient has reported feeling dizziness, lightheadedness, or values being significantly higher/lower than usual. "
            "Prioritize patient safety: advise them to immediately sit or lie down to prevent falls, avoid driving or operating machinery, sip water, and promptly seek medical evaluation or emergency care if symptoms persist or are accompanied by chest pain, severe headache, or shortness of breath."
        )

    if not client:
        if is_dizzy_or_abnormal:
            return (
                f"⚠️ Urgent Safety Advice Regarding Your Symptoms:\n"
                f"Feeling dizzy, lightheaded, or experiencing values significantly different from your usual baseline ({cur_str}) requires immediate clinical caution. "
                f"Please sit or lie down immediately in a safe, comfortable position to prevent fainting or falls, and do not attempt to drive or operate machinery. "
                f"Sip water slowly and rest quietly while monitoring whether your symptoms subside. "
                f"Because dizziness paired with abnormal {category_name} can indicate acute vascular shifts, hypotension, or metabolic imbalance, we strongly advise you to contact your physician or visit an urgent care center promptly. If you experience chest tightness, shortness of breath, or numbness, call emergency medical services immediately."
            )
        return (
            f"Regarding your question about {category_name} (latest reading: {cur_str}): "
            f"Daily fluctuations are influenced by lifestyle factors like hydration, nutrition, restorative sleep, and stress levels. "
            f"Adopting balanced daily routines such as moderate movement and reduced processed foods generally supports positive trends. "
            f"Always consult your primary care doctor for specific personal treatment plans or if you notice recurring abnormal symptoms."
        )

    prompt = f"""
You are an empathetic, clinical health assistant for MediTrust.
A patient has a follow-up question regarding their {category_name} tracking and recent AI insight.

Context:
- Category: {category_name}
- Latest Reading: {cur_str}
- Previous AI Clinical Insight:
"{previous_insight}"

Patient's Question:
"{question}"

{dizziness_guidance}

Task:
Respond in 3 to 5 clear, compassionate, and medically grounded sentences that:
1. Directly and helpfully answer the patient's specific question.
2. If the patient reported dizziness, lightheadedness, shakiness, or values being much higher/lower than usual:
   - Provide immediate safety precautions (sit/lie down immediately, avoid driving, sip water).
   - Strongly emphasize seeking prompt evaluation from a doctor or urgent care.
3. Suggest practical dietary, hydration, or lifestyle precautions relevant to their question.
4. Maintain medical safety: Do NOT prescribe medications, adjust drug dosages, or diagnose conditions.

Output plain text only.
"""

    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.3,
            ),
        )
        ans = response.text.strip()
        return ans if ans else "Thank you for asking. Maintaining balanced lifestyle habits supports optimal health. Please discuss any persistent questions with your healthcare provider."
    except Exception:
        if is_dizzy_or_abnormal:
            return (
                f"⚠️ Urgent Safety Advice: Feeling dizzy or noting values outside your typical baseline ({cur_str}) warrants immediate caution. "
                f"Please sit or lie down safely, avoid driving, sip water, and consult your doctor or urgent care center promptly for clinical evaluation."
            )
        return (
            f"Regarding your question about {category_name} (latest reading: {cur_str}): "
            f"Daily fluctuations are influenced by lifestyle factors like hydration, nutrition, restorative sleep, and stress levels. "
            f"Adopting balanced daily routines such as moderate movement and reduced processed foods generally supports positive trends. "
            f"Always consult your primary care doctor for specific personal treatment plans or if you notice recurring abnormal symptoms."
        )
    finally:
        client.close()
