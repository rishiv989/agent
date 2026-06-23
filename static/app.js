// Frontend state
let currentMode = 'direct';
let activeJobId = null;
let logPollingInterval = null;
let lastLogLength = 0;

// DOM Elements
const targetUrlInput = document.getElementById('target-url');
const cloneForm = document.getElementById('clone-form');
const optionCards = document.querySelectorAll('.option-card');
const btnSubmit = document.getElementById('btn-submit');
const btnText = document.getElementById('btn-text');
const btnSpinner = document.getElementById('btn-spinner');

const terminalSection = document.getElementById('terminal-section');
const currentStage = document.getElementById('current-stage');
const progressBar = document.getElementById('progress-bar');
const consoleLogs = document.getElementById('console-logs');

const historyBody = document.getElementById('history-body');

const btnSettings = document.getElementById('btn-settings');
const settingsModal = document.getElementById('settings-modal');
const settingsClose = document.getElementById('settings-close');
const btnCancelSettings = document.getElementById('btn-cancel-settings');
const settingsForm = document.getElementById('settings-form');

const settingProvider = document.getElementById('setting-provider');
const settingGeminiKey = document.getElementById('setting-gemini-key');
const settingAnthropicKey = document.getElementById('setting-anthropic-key');
const geminiStatus = document.getElementById('gemini-status');
const anthropicStatus = document.getElementById('anthropic-status');

// Page Init
document.addEventListener('DOMContentLoaded', () => {
    fetchHistory();
    fetchSettings();
    
    // Toggle clone mode options
    optionCards.forEach(card => {
        card.addEventListener('click', () => {
            optionCards.forEach(c => c.classList.remove('active'));
            card.classList.add('active');
            currentMode = card.getAttribute('data-mode');
        });
    });
    
    // Form submission
    cloneForm.addEventListener('submit', handleCloneSubmit);
    
    // Settings modal triggers
    btnSettings.addEventListener('click', () => {
        fetchSettings();
        settingsModal.classList.remove('hidden');
    });
    
    const closeModal = () => settingsModal.classList.add('hidden');
    settingsClose.addEventListener('click', closeModal);
    btnCancelSettings.addEventListener('click', closeModal);
    
    settingsForm.addEventListener('submit', handleSettingsSave);
});

// APIs Integration
async function fetchHistory() {
    try {
        const res = await fetch('/api/jobs');
        if (!res.ok) throw new Error("Failed to load history");
        const jobs = await res.ok ? await res.json() : [];
        renderHistory(jobs);
    } catch (err) {
        console.error("Error fetching history:", err);
    }
}

async function fetchSettings() {
    try {
        const res = await fetch('/api/settings');
        if (!res.ok) throw new Error("Failed to load settings");
        const config = await res.json();
        
        settingProvider.value = config.LLM_PROVIDER || 'gemini';
        
        // Show whether they are active
        if (config.gemini_configured) {
            geminiStatus.textContent = "Configured (Saved)";
            geminiStatus.className = "input-hint active";
            settingGeminiKey.placeholder = "••••••••••••••••";
        } else {
            geminiStatus.textContent = "Not configured";
            geminiStatus.className = "input-hint";
            settingGeminiKey.placeholder = "Enter GEMINI_API_KEY";
        }
        
        if (config.anthropic_configured) {
            anthropicStatus.textContent = "Configured (Saved)";
            anthropicStatus.className = "input-hint active";
            settingAnthropicKey.placeholder = "••••••••••••••••";
        } else {
            anthropicStatus.textContent = "Not configured";
            anthropicStatus.className = "input-hint";
            settingAnthropicKey.placeholder = "Enter ANTHROPIC_API_KEY";
        }
    } catch (err) {
        console.error("Error fetching settings:", err);
    }
}

async function handleSettingsSave(e) {
    e.preventDefault();
    
    const payload = {
        gemini_key: settingGeminiKey.value.trim(),
        anthropic_key: settingAnthropicKey.value.trim(),
        llm_provider: settingProvider.value
    };
    
    try {
        const res = await fetch('/api/settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        
        if (!res.ok) throw new Error("Failed saving settings");
        
        // Clear input values to hide secret key
        settingGeminiKey.value = '';
        settingAnthropicKey.value = '';
        
        settingsModal.classList.add('hidden');
        alert("Settings saved successfully!");
    } catch (err) {
        alert("Error saving settings: " + err.message);
    }
}

async function handleCloneSubmit(e) {
    e.preventDefault();
    
    const url = targetUrlInput.value.trim();
    if (!url) return;
    
    // Set UI State
    btnSubmit.disabled = true;
    btnText.textContent = 'Processing...';
    btnSpinner.classList.remove('hidden');
    
    // Clear logs console
    consoleLogs.innerHTML = '';
    terminalSection.classList.remove('hidden');
    updateProgress(10, "Queued");
    
    lastLogLength = 0;
    
    try {
        const res = await fetch('/api/clone', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ url, mode: currentMode })
        });
        
        if (!res.ok) {
            const data = await res.json();
            throw new Error(data.detail || "Server error occurred");
        }
        
        const job = await res.json();
        activeJobId = job.id;
        
        // Start status polling
        startLogPolling(job.id);
    } catch (err) {
        appendLog(`[ERROR] Start failed: ${err.message}`, 'error');
        resetSubmitButton();
        updateProgress(100, "Initialization failed", true);
    }
}

function startLogPolling(jobId) {
    if (logPollingInterval) clearInterval(logPollingInterval);
    
    logPollingInterval = setInterval(async () => {
        try {
            const res = await fetch(`/api/jobs/${jobId}/logs`);
            if (!res.ok) throw new Error("Failed status fetch");
            const data = await res.json();
            
            // Print new logs
            if (data.logs && data.logs.length > lastLogLength) {
                for (let i = lastLogLength; i < data.logs.length; i++) {
                    const text = data.logs[i];
                    let type = 'info';
                    if (text.includes("ERROR") || text.includes("failed")) type = 'error';
                    else if (text.includes("successfully") || text.includes("complete")) type = 'success';
                    
                    appendLog(text, type);
                }
                lastLogLength = data.logs.length;
            }
            
            // Map status to progress bar
            const statusMap = {
                'queued': { pct: 10, label: 'Queued' },
                'scraping': { pct: 30, label: 'Running Scraper...' },
                'assets_download': { pct: 60, label: 'Downloading Assets...' },
                'ai_analysis': { pct: 75, label: 'AI Structural Analysis...' },
                'ai_generation': { pct: 85, label: 'AI Generating Code Modules...' },
                'assembling': { pct: 95, label: 'Assembling Code Package...' },
                'completed': { pct: 100, label: 'Completed successfully!' },
                'failed': { pct: 100, label: 'Failed' }
            };
            
            const state = statusMap[data.status] || { pct: 50, label: 'Processing...' };
            
            updateProgress(state.pct, state.label, data.status === 'failed');
            
            if (data.status === 'completed' || data.status === 'failed') {
                clearInterval(logPollingInterval);
                logPollingInterval = null;
                activeJobId = null;
                resetSubmitButton();
                fetchHistory(); // Reload table
            }
        } catch (err) {
            console.error("Polling logs error:", err);
        }
    }, 1200);
}

// Helpers
function updateProgress(percentage, text, isFailed = false) {
    progressBar.style.width = `${percentage}%`;
    currentStage.textContent = text;
    
    if (isFailed) {
        progressBar.style.background = 'var(--error)';
        progressBar.style.boxShadow = '0 0 10px var(--error-glow)';
        currentStage.style.color = 'var(--error)';
    } else {
        progressBar.style.background = 'linear-gradient(to right, var(--primary), var(--secondary))';
        progressBar.style.boxShadow = '0 0 10px var(--primary-glow)';
        currentStage.style.color = 'var(--text-main)';
    }
}

function appendLog(text, type) {
    const el = document.createElement('div');
    el.className = `log-entry log-${type}`;
    el.textContent = `> ${text}`;
    consoleLogs.appendChild(el);
    consoleLogs.scrollTop = consoleLogs.scrollHeight;
}

function resetSubmitButton() {
    btnSubmit.disabled = false;
    btnText.textContent = 'Initiate Clone';
    btnSpinner.classList.add('hidden');
}

function renderHistory(jobs) {
    if (!jobs || jobs.length === 0) {
        historyBody.innerHTML = `
            <tr class="empty-row">
                <td colspan="5">No clones initiated yet. Start by entering a URL above.</td>
            </tr>`;
        return;
    }
    
    let html = '';
    jobs.forEach(job => {
        const domain = job.url.replace('https://', '').replace('http://', '').split('/')[0];
        const statusBadge = `<span class="badge badge-${job.status}">${job.status.replace('_', ' ')}</span>`;
        
        let actionCell = '<span class="text-dark">N/A</span>';
        if (job.status === 'completed' && job.download_url) {
            actionCell = `<a href="${job.download_url}" class="btn btn-secondary" style="padding: 6px 12px; font-size: 0.8rem; border-radius: 6px;">Download ZIP</a>`;
        } else if (job.status === 'failed') {
            actionCell = '<span class="text-error" style="color: var(--error); font-weight:500;">Failed</span>';
        } else {
            actionCell = '<span class="spinner" style="border-width: 1px; width: 12px; height: 12px; display:inline-block;"></span>';
        }
        
        const timestamp = new Date().toLocaleTimeString(); // simple format
        
        html += `
            <tr>
                <td style="font-weight: 600;">${domain}</td>
                <td><span style="font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.5px;">${job.mode}</span></td>
                <td>${statusBadge}</td>
                <td style="color: var(--text-muted); font-size: 0.8rem;">${timestamp}</td>
                <td>${actionCell}</td>
            </tr>`;
    });
    
    historyBody.innerHTML = html;
}
