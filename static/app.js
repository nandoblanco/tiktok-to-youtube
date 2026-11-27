"use strict";

const form = document.querySelector("#submit-form");
const urlInput = document.querySelector("#url");
const submitButton = document.querySelector("#submit-button");
const urlHelp = document.querySelector("#url-help");
const feedback = document.querySelector("#feedback");
const historyList = document.querySelector("#history-list");
const connection = document.querySelector("#connection");
const statuses = { queued: "Queued", downloading: "Downloading", converting: "Converting to MP4", uploading: "Uploading", uploaded: "Uploaded", failed: "Failed", check_required: "Check YouTube Studio" };
let lastHistory = "";
let refreshTimer;

form.addEventListener("submit", function (event) {
    event.preventDefault();
    submitButton.disabled = true;
    submitButton.textContent = "Adding to queue…";
    urlInput.removeAttribute("aria-invalid");
    api("/api/jobs", { url: urlInput.value.trim() }).then(function () {
        feedback.className = "";
        feedback.textContent = "Added to your queue. You can close this page; processing continues on your computer.";
        urlInput.value = "";
        return refresh();
    }).catch(function (error) {
        feedback.className = "error";
        feedback.textContent = error.message;
        urlInput.setAttribute("aria-invalid", "true");
    }).finally(function () {
        submitButton.disabled = false;
        submitButton.textContent = "Send to YouTube";
    });
});

initialize().catch(showConnectionError);

async function api(path, body) {
    const options = body === undefined ? {} : {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Requested-With": "shorts-app" },
        body: JSON.stringify(body)
    };
    const response = await fetch(path, options);
    const text = await response.text();
    let result = {};
    if (text) {
        try {
            result = JSON.parse(text);
        } catch {
            result = {};
        }
    }
    if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);
    return result;
}

async function initialize() {
    const key = new URLSearchParams(window.location.hash.slice(1)).get("key");
    if (key) {
        window.history.replaceState(null, "", window.location.pathname);
        await api("/api/session", { key });
    }
    await refresh();
}

async function refresh() {
    clearTimeout(refreshTimer);
    try {
        const result = await api("/api/jobs");
        connection.hidden = result.connected;
        connection.textContent = "YouTube setup is pending. Links stay safely queued until the channel is connected from the backend.";
        if (result.visibility) {
            const kids = result.made_for_kids ? "Made for kids" : "Not made for kids";
            urlHelp.textContent = `Uploads automatically as ${result.visibility} · ${kids}`;
        }
        const serialized = JSON.stringify(result.jobs);
        if (serialized !== lastHistory) {
            lastHistory = serialized;
            renderJobs(result.jobs);
        }
    } catch (error) {
        showConnectionError(error);
    } finally {
        refreshTimer = setTimeout(refresh, 4000);
    }
}

function showConnectionError(error) {
    connection.hidden = false;
    connection.textContent = error.message;
}

function element(tag, text, className) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
}

function videoLink(value, label, hosts) {
    const url = new URL(value);
    if (url.protocol !== "https:" || !hosts.includes(url.hostname)) return element("span", "Invalid video link");
    const link = element("a", label);
    link.href = url.href;
    return link;
}

function renderJobs(jobs) {
    document.querySelector("#count").textContent = `${jobs.length}${jobs.length === 200 ? " most recent" : ""}`;
    document.querySelector("#empty").hidden = jobs.length !== 0;
    const fragment = document.createDocumentFragment();
    jobs.forEach(function (job) {
        const article = element("article", "", "job");
        const top = element("div", "", "job-top");
        top.append(element("h3", job.title || `Submission #${job.id}`), element("span", statuses[job.status], `badge ${job.status}`));
        const links = element("div", "", "job-links");
        links.append(videoLink(job.source_url, "Original TikTok", ["www.tiktok.com", "tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"]));
        if (job.youtube_url) links.append(videoLink(job.youtube_url, "Watch on YouTube", ["www.youtube.com"]));
        article.append(top, links);
        const date = new Date(job.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
        article.append(element("p", `${date}${job.creator ? ` · ${job.creator}` : ""}${job.visibility ? ` · ${job.visibility}` : ""}`, "job-meta"));
        if (job.error) article.append(element("p", job.error, "job-error"));
        if (job.description) article.append(element("p", job.description, "metadata"));
        fragment.append(article);
    });
    historyList.replaceChildren(fragment);
}
