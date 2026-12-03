/**
 * ai_insights.js - Interactive AI Health Insights & Q&A Client for MediTrust
 * Enhanced with Streaming Typewriter Effects & Bullet Point Formatting
 */

function initAIInsights() {
    const configEl = document.getElementById("aiInsightConfig");
    if (!configEl) return;

    const category = configEl.dataset.category || "blood_pressure";
    const promptCard = document.getElementById("aiInsightPrompt");
    const generateBtn = document.getElementById("aiGenerateInsightBtn");
    const spinner = document.getElementById("aiInsightSpinner");
    const spinnerText = document.getElementById("aiInsightSpinnerText");
    const spinnerIcon = document.getElementById("aiInsightSpinnerIcon");
    const timerText = document.getElementById("aiInsightTimer");
    const content = document.getElementById("aiInsightContent");
    const emptyBox = document.getElementById("aiInsightEmpty");
    const paragraph = document.getElementById("aiInsightParagraph");
    const refreshBtn = document.getElementById("refreshInsightBtn");
    const askBtn = document.getElementById("aiAskFollowupBtn");
    const questionInput = document.getElementById("aiFollowupInput");
    const qaThread = document.getElementById("aiQaThread");
    const qaSpinner = document.getElementById("aiQaSpinner");
    const qaSpinnerText = document.getElementById("aiQaSpinnerText");

    let currentInsight = "";
    let insightTimerInterval = null;
    let insightStepInterval = null;
    let qaStepInterval = null;

    // Parse and render formatted bullet points with typewriter animation
    function renderBulletedTypewriter(container, rawText, onComplete = null) {
        container.innerHTML = "";
        
        // Clean and extract bullet lines
        const lines = rawText
            .split("\n")
            .map(l => l.trim())
            .filter(l => l.length > 0);

        const listWrap = document.createElement("div");
        listWrap.className = "ai-bullet-list";
        listWrap.style.cssText = "display: flex; flex-direction: column; gap: 10px;";
        container.appendChild(listWrap);

        let lineIdx = 0;

        function typeNextBullet() {
            if (lineIdx >= lines.length) {
                if (onComplete) onComplete();
                return;
            }

            const rawLine = lines[lineIdx];
            // Remove leading bullet symbols
            const cleanLine = rawLine.replace(/^[•\-\*\d+\.]\s*/, "").trim();

            const itemCard = document.createElement("div");
            itemCard.className = "ai-bullet-item";
            itemCard.style.cssText = "display: flex; align-items: flex-start; gap: 10px; background: #ffffff; padding: 12px 14px; border-radius: 10px; border: 1px solid #e2e8f0; box-shadow: 0 1px 3px rgba(0,0,0,0.03);";

            // Determine bullet icon / theme based on content
            let iconText = "🔹";
            let borderColor = "#e2e8f0";
            let bgTint = "#ffffff";

            if (cleanLine.toLowerCase().includes("actionable") || cleanLine.toLowerCase().includes("diet") || cleanLine.toLowerCase().includes("nutrition")) {
                iconText = "🥗";
                borderColor = "#a7f3d0";
                bgTint = "#f0fdf4";
            } else if (cleanLine.toLowerCase().includes("doctor") || cleanLine.toLowerCase().includes("advisory") || cleanLine.toLowerCase().includes("precaution") || cleanLine.toLowerCase().includes("consult")) {
                iconText = "🩺";
                borderColor = "#fed7aa";
                bgTint = "#fffbeb";
            } else if (cleanLine.toLowerCase().includes("reading") || cleanLine.toLowerCase().includes("classification")) {
                iconText = "📊";
                borderColor = "#99f6e4";
                bgTint = "#f0fdfa";
            }

            itemCard.style.borderColor = borderColor;
            itemCard.style.backgroundColor = bgTint;

            const iconSpan = document.createElement("span");
            iconSpan.style.cssText = "font-size: 16px; line-height: 1.4; flex-shrink: 0;";
            iconSpan.textContent = iconText;
            itemCard.appendChild(iconSpan);

            const textSpan = document.createElement("div");
            textSpan.style.cssText = "flex: 1; font-size: 13.5px; line-height: 1.6; color: #1e293b;";
            itemCard.appendChild(textSpan);

            listWrap.appendChild(itemCard);

            // Typewriter on this bullet line
            const cursor = document.createElement("span");
            cursor.className = "typing-cursor";
            cursor.textContent = "▌";
            cursor.style.cssText = "display:inline-block; font-weight:900; color:#087E75; animation:blink 0.8s infinite; margin-left:2px;";
            textSpan.appendChild(cursor);

            // Check if there is a "Header: Text" pattern
            const colonIdx = cleanLine.indexOf(":");
            let prefixHeader = "";
            let remainingText = cleanLine;

            if (colonIdx > 0 && colonIdx < 45) {
                prefixHeader = cleanLine.substring(0, colonIdx + 1);
                remainingText = cleanLine.substring(colonIdx + 1).trim();
            }

            if (prefixHeader) {
                const strong = document.createElement("strong");
                strong.style.color = "#0f766e";
                strong.style.marginRight = "6px";
                strong.textContent = prefixHeader;
                textSpan.insertBefore(strong, cursor);
            }

            const words = remainingText.split(" ");
            let wIdx = 0;

            function wordStep() {
                if (wIdx < words.length) {
                    const wordNode = document.createTextNode((wIdx > 0 ? " " : "") + words[wIdx]);
                    textSpan.insertBefore(wordNode, cursor);
                    wIdx++;
                    const pause = (words[wIdx - 1].includes(".") || words[wIdx - 1].includes(",")) ? 35 : 12;
                    setTimeout(wordStep, pause);
                } else {
                    cursor.remove();
                    lineIdx++;
                    setTimeout(typeNextBullet, 60);
                }
            }

            wordStep();
        }

        typeNextBullet();
    }

    // Generic typewriter for single paragraphs (e.g. Q&A responses)
    function typeWriter(element, text, speed = 14, onComplete = null) {
        element.innerHTML = "";
        const cursor = document.createElement("span");
        cursor.className = "typing-cursor";
        cursor.textContent = "▌";
        cursor.style.cssText = "display:inline-block; font-weight:900; color:#087E75; animation:blink 0.8s infinite; margin-left:2px;";
        element.appendChild(cursor);

        const words = text.split(" ");
        let i = 0;

        function step() {
            if (i < words.length) {
                const span = document.createTextNode((i > 0 ? " " : "") + words[i]);
                element.insertBefore(span, cursor);
                i++;
                const lastWord = words[i - 1];
                const pause = (lastWord.includes(".") || lastWord.includes("\n") || lastWord.includes("!") || lastWord.includes("?")) ? 45 : speed;
                setTimeout(step, pause);
            } else {
                cursor.remove();
                if (onComplete) onComplete();
            }
        }
        step();
    }

    const insightMilestones = [
        { text: "💾 Decoding biometric readings & fetching historical database logs...", icon: "💾" },
        { text: "📊 Analyzing previous records & chronological trend patterns...", icon: "📊" },
        { text: "🩺 Cross-referencing clinical reference intervals & organ workload...", icon: "🩺" },
        { text: "🥗 Synthesizing personalized lifestyle, hydration & dietary steps...", icon: "🥗" },
        { text: "👨‍⚕️ Evaluating severity boundaries & doctor consultation guidance...", icon: "👨‍⚕️" },
        { text: "✨ Finalizing 5–6 key clinical points... almost ready!", icon: "✨" }
    ];

    function stopInsightBuffering() {
        if (insightTimerInterval) {
            clearInterval(insightTimerInterval);
            insightTimerInterval = null;
        }
        if (insightStepInterval) {
            clearInterval(insightStepInterval);
            insightStepInterval = null;
        }
    }

    function startInsightBuffering() {
        stopInsightBuffering();

        if (spinnerText) {
            spinnerText.textContent = insightMilestones[0].text;
            spinnerText.style.opacity = 1;
        }
        if (spinnerIcon) {
            spinnerIcon.textContent = insightMilestones[0].icon;
        }
        if (timerText) {
            timerText.textContent = "Analyzing: 1s";
        }

        let elapsedSeconds = 1;
        insightTimerInterval = setInterval(function () {
            elapsedSeconds++;
            if (timerText) {
                timerText.textContent = "Analyzing: " + elapsedSeconds + "s";
            }
        }, 1000);

        let stepIdx = 0;
        insightStepInterval = setInterval(function () {
            stepIdx++;
            if (stepIdx < insightMilestones.length) {
                if (spinnerText) {
                    spinnerText.style.opacity = 0;
                    setTimeout(function () {
                        spinnerText.textContent = insightMilestones[stepIdx].text;
                        if (spinnerIcon) spinnerIcon.textContent = insightMilestones[stepIdx].icon;
                        spinnerText.style.opacity = 1;
                    }, 200);
                }
            } else {
                clearInterval(insightStepInterval);
            }
        }, 1800);
    }

    function showReadyPrompt() {
        stopInsightBuffering();
        if (spinner) spinner.style.display = "none";
        if (content) content.style.display = "none";
        if (emptyBox) emptyBox.style.display = "none";
        if (promptCard) promptCard.style.display = "block";
    }

    function loadInsight() {
        if (!spinner || !content) return;
        if (promptCard) promptCard.style.display = "none";
        spinner.style.display = "block";
        content.style.display = "none";
        if (emptyBox) emptyBox.style.display = "none";

        startInsightBuffering();

        fetch("/api/health-insights/generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ category: category })
        })
        .then(res => res.json())
        .then(data => {
            stopInsightBuffering();
            spinner.style.display = "none";
            if (data.success && data.insight) {
                currentInsight = data.insight;
                sessionStorage.setItem("meditrust_cached_insight_" + category, data.insight);
                content.style.display = "block";
                // Render as structured 5-6 bullet points with typewriter
                renderBulletedTypewriter(paragraph, data.insight);
            } else {
                if (emptyBox) {
                    emptyBox.textContent = data.error || "No measurement records available yet.";
                    emptyBox.style.display = "block";
                }
            }
        })
        .catch(err => {
            stopInsightBuffering();
            spinner.style.display = "none";
            if (emptyBox) {
                emptyBox.textContent = "Unable to load AI insight at this moment.";
                emptyBox.style.display = "block";
            }
        });
    }

    if (generateBtn) {
        generateBtn.addEventListener("click", function () {
            loadInsight();
        });
    }

    if (refreshBtn) {
        refreshBtn.addEventListener("click", function () {
            sessionStorage.removeItem("meditrust_cached_insight_" + category);
            loadInsight();
        });
    }

    const qaMilestones = [
        "💬 Reviewing query context & previous clinical insight...",
        "🩺 Checking symptom safety thresholds (dizziness, spikes, drops)...",
        "🥗 Evaluating dietary & hydration recommendations...",
        "✨ Formulating personalized clinical safety response..."
    ];

    function handleAsk() {
        const question = (questionInput ? questionInput.value : "").trim();
        if (!question) {
            alert("Please enter a question.");
            return;
        }

        // Add user question bubble to thread
        const userBubble = document.createElement("div");
        userBubble.style.cssText = "align-self: flex-end; max-width: 85%; background: linear-gradient(135deg, #087f78, #0f766e); color: white; padding: 10px 16px; border-radius: 14px 14px 2px 14px; font-size: 13.5px; box-shadow: 0 4px 10px rgba(8, 127, 120, 0.15); animation: fadeIn 0.2s ease-in;";
        userBubble.innerHTML = "<strong>You:</strong> " + escapeHtml(question);
        qaThread.appendChild(userBubble);

        questionInput.value = "";
        askBtn.disabled = true;

        if (qaSpinner) {
            qaSpinner.style.display = "block";
            if (qaSpinnerText) {
                qaSpinnerText.textContent = qaMilestones[0];
            }
            let qaStepIdx = 0;
            if (qaStepInterval) clearInterval(qaStepInterval);
            qaStepInterval = setInterval(function () {
                qaStepIdx++;
                if (qaStepIdx < qaMilestones.length) {
                    if (qaSpinnerText) qaSpinnerText.textContent = qaMilestones[qaStepIdx];
                } else {
                    clearInterval(qaStepInterval);
                }
            }, 1600);
        }

        fetch("/api/health-insights/ask", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                category: category,
                question: question,
                previous_insight: currentInsight
            })
        })
        .then(res => res.json())
        .then(data => {
            if (qaStepInterval) clearInterval(qaStepInterval);
            if (qaSpinner) qaSpinner.style.display = "none";
            askBtn.disabled = false;

            const isWarning = question.toLowerCase().includes("dizzy") ||
                              question.toLowerCase().includes("dizziness") ||
                              (data.answer && data.answer.includes("⚠️"));

            const aiBubble = document.createElement("div");
            aiBubble.style.cssText = `align-self: flex-start; max-width: 92%; background: ${isWarning ? '#fffbeb' : '#ffffff'}; color: #1e293b; border: 1.5px solid ${isWarning ? '#f59e0b' : '#bbf7d0'}; padding: 14px 18px; border-radius: 14px 14px 14px 2px; font-size: 13.5px; line-height: 1.7; box-shadow: 0 4px 12px rgba(0,0,0,0.04); animation: fadeIn 0.25s ease-in;`;

            const headerDiv = document.createElement("div");
            headerDiv.style.cssText = "display: flex; align-items: center; gap: 6px; margin-bottom: 8px;";
            headerDiv.innerHTML = isWarning 
                ? "<strong style='color: #b45309;'>⚠️ MediTrust Clinical Safety Guidance</strong>"
                : "<strong style='color: #065f46;'>✨ MediTrust Clinical Intelligence</strong>";
            aiBubble.appendChild(headerDiv);

            const textSpan = document.createElement("div");
            aiBubble.appendChild(textSpan);
            qaThread.appendChild(aiBubble);

            if (data.success && data.answer) {
                typeWriter(textSpan, data.answer, 14);
            } else {
                textSpan.innerHTML = "<span style='color: #dc2626;'>Could not answer question: " + escapeHtml(data.error || "Unknown error") + "</span>";
            }
        })
        .catch(err => {
            if (qaStepInterval) clearInterval(qaStepInterval);
            if (qaSpinner) qaSpinner.style.display = "none";
            askBtn.disabled = false;
            const errBubble = document.createElement("div");
            errBubble.style.cssText = "align-self: flex-start; background: #fee2e2; color: #991b1b; padding: 10px 14px; border-radius: 10px; font-size: 13px;";
            errBubble.textContent = "Network error while reaching AI assistant.";
            qaThread.appendChild(errBubble);
        });
    }

    if (askBtn) {
        askBtn.addEventListener("click", handleAsk);
    }

    if (questionInput) {
        questionInput.addEventListener("keydown", function (e) {
            if (e.key === "Enter") {
                e.preventDefault();
                handleAsk();
            }
        });
    }

    function escapeHtml(text) {
        const div = document.createElement("div");
        div.textContent = text;
        return div.innerHTML;
    }

    // Attach submit listener to measurement forms so we know when patient logs a new reading
    const measureForms = document.querySelectorAll("form:not(#logoutForm):not(#verifyUploadForm)");
    measureForms.forEach(f => {
        f.addEventListener("submit", function () {
            sessionStorage.setItem("meditrust_new_measurement_" + category, "true");
        });
    });

    // Check if patient just saved a new measurement
    const flashElements = document.querySelectorAll(".alert, p[style*='color: #087e75'], .flash-message, [role='alert']");
    const hasSavedFlash = Array.from(flashElements).some(el => {
        const t = el.textContent.toLowerCase();
        return t.includes("saved successfully") || t.includes("measurement saved") || t.includes("record saved");
    });
    const hasNewMeasurementFlag = sessionStorage.getItem("meditrust_new_measurement_" + category) === "true";

    if (hasSavedFlash || hasNewMeasurementFlag) {
        // Patient logged a new value -> clear flags and auto-generate insight for the new value
        sessionStorage.removeItem("meditrust_new_measurement_" + category);
        sessionStorage.removeItem("meditrust_cached_insight_" + category);
        loadInsight();
    } else {
        // Patient only clicked/navigated to the page -> DO NOT auto-generate!
        // Show cached insight if already generated in this session, otherwise show ready prompt card
        const cachedInsight = sessionStorage.getItem("meditrust_cached_insight_" + category);
        if (cachedInsight) {
            currentInsight = cachedInsight;
            if (promptCard) promptCard.style.display = "none";
            if (spinner) spinner.style.display = "none";
            if (content) content.style.display = "block";
            renderBulletedTypewriter(paragraph, cachedInsight);
        } else {
            showReadyPrompt();
        }
    }
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initAIInsights);
} else {
    initAIInsights();
}
