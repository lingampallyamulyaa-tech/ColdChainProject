/* =========================================================
   Module 3: Temperature & Humidity Monitoring Script
   - Calls Flask API every 5 seconds to simulate & save readings
   - Supports Pause/Resume, Simulate Safe, Simulate Excursion
   - Supports Manual Test Reading input
   - Draws crisp SVG line charts (no external libraries needed)
   ========================================================= */

(function () {
    const bootstrapEl = document.getElementById("monitoring-bootstrap");
    if (!bootstrapEl) {
        return; // No shipments available yet
    }

    const initialData = JSON.parse(bootstrapEl.textContent);
    const shipment = initialData.shipment;
    let readings = Array.isArray(initialData.readings) ? initialData.readings : [];
    let activeExcursion = initialData.active_excursion || null;

    // Keep last 30 readings on screen to stay fast and readable
    const MAX_POINTS = 30;
    const INTERVAL_MS = 5000;

    let autoEnabled = true;
    let timerId = null;

    // Grab UI elements
    const currentTempEl = document.getElementById("current-temp-value");
    const currentHumidityEl = document.getElementById("current-humidity-value");
    const tempKpiCard = document.getElementById("temp-kpi-card");
    const statusKpiCard = document.getElementById("status-kpi-card");
    const statusBadgeEl = document.getElementById("current-status-badge");
    const lastUpdatedEl = document.getElementById("last-updated-note");
    const feedbackEl = document.getElementById("monitor-feedback");
    const activeExcBannerEl = document.getElementById("active-excursion-banner");
    const liveIndicatorEl = document.getElementById("live-indicator");
    const toggleAutoBtn = document.getElementById("toggle-auto-btn");
    const simSafeBtn = document.getElementById("sim-safe-btn");
    const simExcursionBtn = document.getElementById("sim-excursion-btn");
    const manualForm = document.getElementById("manual-reading-form");
    const manualTempInput = document.getElementById("manual-temp");
    const manualHumidityInput = document.getElementById("manual-humidity");
    const tempChartContainer = document.getElementById("temp-chart-container");
    const humidityChartContainer = document.getElementById("humidity-chart-container");
    const readingsBody = document.getElementById("readings-table-body");
    const readingsEmpty = document.getElementById("readings-empty-state");
    const readingsCountBadge = document.getElementById("readings-count-badge");

    function formatShortTime(timestamp) {
        // Converts "2026-12-21 18:55:04" -> "18:55:04"
        const parts = String(timestamp || "").split(" ");
        return parts.length > 1 ? parts[1] : timestamp;
    }

    function formatSourceLabel(source) {
        if (source === "simulated_excursion") return "Simulated Excursion";
        if (source === "manual") return "Manual Test";
        return "Auto Sensor";
    }

    function showFeedback(message, type) {
        feedbackEl.textContent = message;
        feedbackEl.className = "alert monitor-feedback " + (type === "error" ? "alert-error" : "alert-success");
        feedbackEl.hidden = false;
    }

    function updateActiveExcursionBanner() {
        if (!activeExcBannerEl) {
            return;
        }
        if (!activeExcursion) {
            activeExcBannerEl.hidden = true;
            return;
        }
        activeExcBannerEl.innerHTML =
            "<strong>⚠ " + activeExcursion.excursion_type + "-Temperature Excursion Active:</strong> " +
            "Latest " + Number(activeExcursion.latest_temp).toFixed(1) + "°C " +
            "(permitted " + Number(activeExcursion.permitted_min).toFixed(1) + "°C – " +
            Number(activeExcursion.permitted_max).toFixed(1) + "°C) · " +
            "Duration: <strong>" + activeExcursion.duration_label + "</strong>. " +
            "<a href='/excursions' class='table-link-alert'>View Excursion Log →</a>";
        activeExcBannerEl.hidden = false;
    }

    function updateSummaryCards() {
        if (readings.length === 0) {
            currentTempEl.textContent = "--°C";
            currentHumidityEl.textContent = "--%";
            statusBadgeEl.textContent = "Waiting...";
            statusBadgeEl.className = "status-badge status-normal";
            lastUpdatedEl.textContent = "No reading recorded yet";
            return;
        }

        const latest = readings[readings.length - 1];
        currentTempEl.textContent = Number(latest.temperature).toFixed(1) + "°C";
        currentHumidityEl.textContent = Number(latest.humidity).toFixed(1) + "%";
        lastUpdatedEl.textContent = "Last reading at " + formatShortTime(latest.recorded_at);

        if (latest.is_excursion) {
            const dirLabel = Number(latest.temperature) > Number(shipment.max_temp) ? "High" : "Low";
            tempKpiCard.className = "kpi-card kpi-alert";
            statusKpiCard.className = "kpi-card kpi-alert";
            statusBadgeEl.textContent = dirLabel + " Excursion Alert";
            statusBadgeEl.className = "status-badge status-excursion";
        } else {
            tempKpiCard.className = "kpi-card kpi-safe";
            statusKpiCard.className = "kpi-card kpi-safe";
            statusBadgeEl.textContent = "Safe";
            statusBadgeEl.className = "status-badge status-normal";
        }
        updateActiveExcursionBanner();
    }

    function updateReadingsTable() {
        readingsCountBadge.textContent = String(readings.length);

        if (readings.length === 0) {
            readingsBody.innerHTML = "";
            readingsEmpty.hidden = false;
            return;
        }

        readingsEmpty.hidden = true;
        // Show newest reading first in the table
        const rowsHtml = readings
            .slice()
            .reverse()
            .map(function (r) {
                const statusClass = r.is_excursion ? "status-excursion" : "status-normal";
                const statusLabel = r.is_excursion ? "Excursion" : "Safe";
                const tempClass = r.is_excursion ? "text-danger" : "";
                return (
                    "<tr>" +
                    "<td class='mono'>" + r.recorded_at + "</td>" +
                    "<td class='mono fw-semibold " + tempClass + "'>" + Number(r.temperature).toFixed(1) + "°C</td>" +
                    "<td class='mono'>" + Number(r.humidity).toFixed(1) + "%</td>" +
                    "<td>" + formatSourceLabel(r.source) + "</td>" +
                    "<td><span class='status-badge " + statusClass + "'>" + statusLabel + "</span></td>" +
                    "</tr>"
                );
            })
            .join("");
        readingsBody.innerHTML = rowsHtml;
    }

    function renderLineChart(container, options) {
        const data = options.data;
        const unit = options.unit;
        const lineColor = options.lineColor;
        const safeBand = options.safeBand || null;

        if (data.length === 0) {
            container.innerHTML = "<div class='chart-empty'>Waiting for readings to plot...</div>";
            return;
        }

        const width = 560;
        const height = 240;
        const padLeft = 48;
        const padRight = 18;
        const padTop = 18;
        const padBottom = 34;
        const plotW = width - padLeft - padRight;
        const plotH = height - padTop - padBottom;

        // Calculate clean Y-axis min and max including safeBand limits when shown
        const values = data.map(function (d) { return d.value; });
        let minY = Math.min.apply(null, values);
        let maxY = Math.max.apply(null, values);

        if (safeBand) {
            minY = Math.min(minY, safeBand.min);
            maxY = Math.max(maxY, safeBand.max);
        }

        const padding = Math.max((maxY - minY) * 0.2, options.minPadding || 1.5);
        minY = Math.floor((minY - padding) * 2) / 2;
        maxY = Math.ceil((maxY + padding) * 2) / 2;
        if (options.clampMin !== undefined) {
            minY = Math.max(options.clampMin, minY);
        }
        if (options.clampMax !== undefined) {
            maxY = Math.min(options.clampMax, maxY);
        }
        if (maxY <= minY) {
            maxY = minY + 1;
        }

        function xForIndex(i) {
            if (data.length === 1) {
                return padLeft + plotW / 2;
            }
            return padLeft + (i / (data.length - 1)) * plotW;
        }

        function yForValue(v) {
            return padTop + ((maxY - v) / (maxY - minY)) * plotH;
        }

        // Build horizontal grid lines (5 ticks)
        let gridSvg = "";
        const ticks = 4;
        for (let t = 0; t <= ticks; t++) {
            const val = minY + ((maxY - minY) * t) / ticks;
            const y = yForValue(val).toFixed(1);
            gridSvg +=
                "<line x1='" + padLeft + "' y1='" + y + "' x2='" + (width - padRight) + "' y2='" + y + "' stroke='#e2e8f0' stroke-width='1' />" +
                "<text x='" + (padLeft - 8) + "' y='" + (Number(y) + 4) + "' text-anchor='end' font-size='11' fill='#64748b' font-family='Consolas, monospace'>" +
                val.toFixed(1) + unit +
                "</text>";
        }

        // Optional shaded safe range band (used for temperature limits)
        let bandSvg = "";
        if (safeBand) {
            const yTop = yForValue(safeBand.max);
            const yBottom = yForValue(safeBand.min);
            const bandH = Math.max(0, yBottom - yTop);
            bandSvg =
                "<rect x='" + padLeft + "' y='" + yTop.toFixed(1) + "' width='" + plotW + "' height='" + bandH.toFixed(1) + "' fill='rgba(16, 185, 129, 0.13)' />" +
                "<line x1='" + padLeft + "' y1='" + yTop.toFixed(1) + "' x2='" + (width - padRight) + "' y2='" + yTop.toFixed(1) + "' stroke='#059669' stroke-width='1' stroke-dasharray='4 4' />" +
                "<line x1='" + padLeft + "' y1='" + yBottom.toFixed(1) + "' x2='" + (width - padRight) + "' y2='" + yBottom.toFixed(1) + "' stroke='#059669' stroke-width='1' stroke-dasharray='4 4' />";
        }

        // Build line path
        const points = data.map(function (d, i) {
            return xForIndex(i).toFixed(1) + "," + yForValue(d.value).toFixed(1);
        });

        const polylineSvg = data.length > 1
            ? "<polyline fill='none' stroke='" + lineColor + "' stroke-width='2.5' stroke-linejoin='round' stroke-linecap='round' points='" + points.join(" ") + "' />"
            : "";

        // Build dots with native SVG tooltips
        const dotsSvg = data.map(function (d, i) {
            const cx = xForIndex(i).toFixed(1);
            const cy = yForValue(d.value).toFixed(1);
            const dotColor = d.isExcursion ? "#dc2626" : lineColor;
            const dotRadius = d.isExcursion ? "5" : "3.8";
            return (
                "<circle cx='" + cx + "' cy='" + cy + "' r='" + dotRadius + "' fill='" + dotColor + "' stroke='#ffffff' stroke-width='1.5'>" +
                "<title>" + d.label + ": " + d.value.toFixed(1) + unit + (d.isExcursion ? " (Excursion)" : "") + "</title>" +
                "</circle>"
            );
        }).join("");

        // Show up to 5 X-axis time labels so they never overlap
        const xIndices = [0];
        if (data.length > 2) {
            const step = Math.max(1, Math.floor((data.length - 1) / 4));
            for (let i = step; i < data.length - 1; i += step) {
                xIndices.push(i);
            }
        }
        if (data.length > 1) {
            xIndices.push(data.length - 1);
        }

        const xLabelsSvg = xIndices.map(function (idx) {
            const x = xForIndex(idx).toFixed(1);
            return (
                "<text x='" + x + "' y='" + (height - 10) + "' text-anchor='middle' font-size='10.5' fill='#64748b' font-family='Consolas, monospace'>" +
                data[idx].label +
                "</text>"
            );
        }).join("");

        container.innerHTML =
            "<svg viewBox='0 0 " + width + " " + height + "' class='line-chart-svg' role='img'>" +
            gridSvg +
            bandSvg +
            "<line x1='" + padLeft + "' y1='" + padTop + "' x2='" + padLeft + "' y2='" + (height - padBottom) + "' stroke='#cbd5e1' stroke-width='1' />" +
            "<line x1='" + padLeft + "' y1='" + (height - padBottom) + "' x2='" + (width - padRight) + "' y2='" + (height - padBottom) + "' stroke='#cbd5e1' stroke-width='1' />" +
            polylineSvg +
            dotsSvg +
            xLabelsSvg +
            "</svg>";
    }

    function renderAll() {
        updateSummaryCards();
        updateReadingsTable();

        renderLineChart(tempChartContainer, {
            data: readings.map(function (r) {
                return {
                    label: formatShortTime(r.recorded_at),
                    value: Number(r.temperature),
                    isExcursion: Boolean(r.is_excursion),
                };
            }),
            unit: "°C",
            lineColor: "#0284c7",
            safeBand: { min: Number(shipment.min_temp), max: Number(shipment.max_temp) },
            minPadding: 1.5,
        });

        renderLineChart(humidityChartContainer, {
            data: readings.map(function (r) {
                return {
                    label: formatShortTime(r.recorded_at),
                    value: Number(r.humidity),
                    isExcursion: false,
                };
            }),
            unit: "%",
            lineColor: "#0ea5a4",
            minPadding: 5,
            clampMin: 0,
            clampMax: 100,
        });
    }

    function appendReading(newReading) {
        readings.push(newReading);
        if (readings.length > MAX_POINTS) {
            readings = readings.slice(readings.length - MAX_POINTS);
        }

        // Track live active excursion state from backend evaluation
        if (newReading.excursion_transition === "resolved") {
            activeExcursion = null;
        } else if (newReading.excursion_event && newReading.excursion_event.status === "Active") {
            activeExcursion = newReading.excursion_event;
        } else if (!newReading.is_excursion) {
            activeExcursion = null;
        }

        renderAll();
    }

    async function triggerSimulation(mode) {
        try {
            const response = await fetch(
                "/api/monitoring/" + encodeURIComponent(shipment.shipment_id) + "/simulate",
                {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ mode: mode }),
                }
            );
            const data = await response.json();
            if (!response.ok) {
                showFeedback(data.error || "Failed to generate simulated reading.", "error");
                return;
            }
            appendReading(data.reading);

            if (data.reading.excursion_transition === "resolved" && data.reading.excursion_event) {
                showFeedback(
                    "Temperature returned to permitted range (" +
                    Number(data.reading.temperature).toFixed(1) + "°C). Previous " +
                    data.reading.excursion_event.excursion_type + " excursion RESOLVED after " +
                    data.reading.excursion_event.duration_label + ".",
                    "success"
                );
            } else if (mode === "excursion" || data.reading.is_excursion) {
                const dirLabel = data.reading.excursion_type || "Temperature";
                showFeedback(
                    dirLabel + " excursion detected & saved: " +
                    Number(data.reading.temperature).toFixed(1) + "°C, " +
                    Number(data.reading.humidity).toFixed(1) + "% RH.",
                    "error"
                );
            } else if (mode === "safe") {
                showFeedback(
                    "Safe reading simulated & saved: " +
                    Number(data.reading.temperature).toFixed(1) + "°C, " +
                    Number(data.reading.humidity).toFixed(1) + "% RH.",
                    "success"
                );
            }
        } catch (err) {
            showFeedback("Could not reach the Flask server. Is 'python app.py' still running?", "error");
        }
    }

    function startAutoSimulation() {
        if (timerId !== null) {
            clearInterval(timerId);
        }
        timerId = setInterval(function () {
            if (autoEnabled) {
                triggerSimulation("auto");
            }
        }, INTERVAL_MS);
    }

    toggleAutoBtn.addEventListener("click", function () {
        autoEnabled = !autoEnabled;
        if (autoEnabled) {
            toggleAutoBtn.textContent = "Pause Auto";
            liveIndicatorEl.innerHTML = "<span class='dot dot-live'></span> Auto: Every 5s";
            liveIndicatorEl.classList.remove("live-pill-paused");
        } else {
            toggleAutoBtn.textContent = "Resume Auto";
            liveIndicatorEl.innerHTML = "<span class='dot dot-paused'></span> Auto: Paused";
            liveIndicatorEl.classList.add("live-pill-paused");
        }
    });

    simSafeBtn.addEventListener("click", function () {
        triggerSimulation("safe");
    });

    simExcursionBtn.addEventListener("click", function () {
        triggerSimulation("excursion");
    });

    manualForm.addEventListener("submit", async function (event) {
        event.preventDefault();
        const temperature = manualTempInput.value;
        const humidity = manualHumidityInput.value;

        try {
            const response = await fetch(
                "/api/monitoring/" + encodeURIComponent(shipment.shipment_id) + "/manual",
                {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        temperature: temperature,
                        humidity: humidity,
                    }),
                }
            );
            const data = await response.json();
            if (!response.ok) {
                showFeedback(data.error || "Please enter valid temperature and humidity values.", "error");
                return;
            }
            appendReading(data.reading);
            if (data.reading.excursion_transition === "resolved" && data.reading.excursion_event) {
                showFeedback(
                    "Manual reading saved — returned to SAFE range at " +
                    Number(data.reading.temperature).toFixed(1) + "°C. Excursion RESOLVED after " +
                    data.reading.excursion_event.duration_label + ".",
                    "success"
                );
            } else if (data.reading.is_excursion) {
                const dirLabel = data.reading.excursion_type || "Temperature";
                showFeedback(
                    "Manual reading saved — " + dirLabel.toUpperCase() + " EXCURSION detected at " +
                    Number(data.reading.temperature).toFixed(1) + "°C!",
                    "error"
                );
            } else {
                showFeedback(
                    "Manual reading saved — SAFE at " +
                    Number(data.reading.temperature).toFixed(1) + "°C, " +
                    Number(data.reading.humidity).toFixed(1) + "% RH.",
                    "success"
                );
            }
            manualTempInput.value = "";
        } catch (err) {
            showFeedback("Could not reach the Flask server. Please check that it is running.", "error");
        }
    });

    // Draw existing readings immediately on page load, then start 5s auto updates
    renderAll();
    if (readings.length === 0) {
        triggerSimulation("auto");
    }
    startAutoSimulation();
})();
