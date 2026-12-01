/** @odoo-module **/

import {
    Component,
    onMounted,
    onWillStart,
    onWillUnmount,
    proxy,
    useState,
} from "@odoo/owl";
import { loadBundle, loadJS } from "@web/core/assets";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const makeReactive = (obj) => {
    if (typeof proxy === "function") {
        return proxy(obj) || obj;
    }
    if (typeof useState === "function") {
        return useState(obj) || obj;
    }
    return obj;
};

export class DripReportingDashboard extends Component {
    static template = "pipeline_email_marketing.ReportingDashboard";

    setup() {
        if (typeof super.setup === "function") {
            super.setup(...arguments);
        }
        this.orm = useService("orm");
        this.action = useService("action");
        this._charts = [];

        this.state = makeReactive({
            loading: true,
            error: "",
            activeTab: "overview",
            options: {
                action_groups: [],
                schedules: [],
                mailing_lists: [],
                campaigns: [],
                responsibles: [],
                cohorts: [],
                languages: ["English", "Spanish"],
            },
            filters: {
                date_preset: "last_30_days",
                date_from: "",
                date_to: "",
                action_group_id: "",
                schedule_id: "",
                mailing_list_id: "",
                campaign_id: "",
                responsible_id: "",
                cohort_group: "",
                language: "",
                trace_status: "",
            },
            dashboard: null,
            campaignsPage: { rows: [], total: 0, offset: 0, limit: 25, search: "" },
            recipientsPage: { rows: [], total: 0, offset: 0, limit: 50, search: "" },
        });

        const initDashboard = async () => {
            if (!window.Chart) {
                try {
                    await loadBundle("web.chartjs_lib");
                } catch (_err) {
                    try {
                        await loadJS("/web/static/lib/Chart/Chart.js");
                    } catch (_err2) {
                        // Chart canvas stays hidden if Chart.js isn't available
                    }
                }
            }
            try {
                this.state.options = await this.orm.call("drip.reporting.dashboard", "get_filter_options", []);
            } catch (err) {
                this.state.error = err?.data?.message || err?.message || "Failed to load reporting filter options.";
            }
            await this.loadOverview();
        };

        if (typeof onWillStart === "function") {
            onWillStart(initDashboard);
        } else {
            Promise.resolve().then(initDashboard);
        }

        if (typeof onMounted === "function") {
            onMounted(() => {
                this.renderOverviewCharts();
            });
        }

        if (typeof onWillUnmount === "function") {
            onWillUnmount(() => {
                this._destroyCharts();
            });
        }
    }

    _destroyCharts() {
        for (const chart of this._charts) {
            try {
                chart.destroy();
            } catch (_err) {
                // ignore
            }
        }
        this._charts = [];
    }

    _cleanFilters() {
        const clean = {};
        for (const [k, v] of Object.entries(this.state.filters)) {
            if (v !== "" && v !== null && v !== undefined) {
                clean[k] = v;
            }
        }
        return clean;
    }

    async loadOverview() {
        this.state.loading = true;
        this.state.error = "";
        try {
            const filters = this._cleanFilters();
            this.state.dashboard = await this.orm.call("drip.reporting.dashboard", "get_dashboard_data", [filters]);
        } catch (err) {
            this.state.error = err?.data?.message || err?.message || "Failed to load reporting metrics.";
        } finally {
            this.state.loading = false;
        }
        if (this.state.activeTab === "overview") {
            requestAnimationFrame(() => requestAnimationFrame(() => this.renderOverviewCharts()));
        }
    }

    async onFilterInput(key, value) {
        this.state.filters[key] = value;
        await this.onFilterChange();
    }

    async onCampaignSearchChange(value) {
        this.state.campaignsPage.search = value;
        await this.loadCampaignsPage(0);
    }

    async onRecipientSearchChange(value) {
        this.state.recipientsPage.search = value;
        await this.loadRecipientsPage(0);
    }

    async loadCampaignsPage(offset = 0) {
        const filters = this._cleanFilters();
        const res = await this.orm.call("drip.reporting.dashboard", "get_campaigns_page", [
            filters,
            offset,
            this.state.campaignsPage.limit,
            this.state.campaignsPage.search || "",
        ]);
        this.state.campaignsPage.rows = res.rows;
        this.state.campaignsPage.total = res.total;
        this.state.campaignsPage.offset = offset;
    }

    async loadRecipientsPage(offset = 0) {
        const filters = this._cleanFilters();
        const res = await this.orm.call("drip.reporting.dashboard", "get_recipients_page", [
            filters,
            offset,
            this.state.recipientsPage.limit,
            this.state.recipientsPage.search || "",
        ]);
        this.state.recipientsPage.rows = res.rows;
        this.state.recipientsPage.total = res.total;
        this.state.recipientsPage.offset = offset;
    }

    async onFilterChange() {
        await this.loadOverview();
        if (this.state.activeTab === "campaigns") {
            await this.loadCampaignsPage(0);
        } else if (this.state.activeTab === "recipients") {
            await this.loadRecipientsPage(0);
        }
    }

    async resetFilters() {
        Object.assign(this.state.filters, {
            date_preset: "last_30_days",
            date_from: "",
            date_to: "",
            action_group_id: "",
            schedule_id: "",
            mailing_list_id: "",
            campaign_id: "",
            responsible_id: "",
            cohort_group: "",
            language: "",
            trace_status: "",
        });
        await this.onFilterChange();
    }

    async selectTab(tab) {
        this.state.activeTab = tab;
        if (tab === "overview") {
            requestAnimationFrame(() => requestAnimationFrame(() => this.renderOverviewCharts()));
        } else if (tab === "campaigns") {
            await this.loadCampaignsPage(0);
        } else if (tab === "recipients") {
            await this.loadRecipientsPage(0);
        }
    }

    _getCanvas(chartName) {
        const rootEl = this.__owl__?.bdom?.el instanceof Element
            ? this.__owl__.bdom.el
            : document.querySelector(".o_drip_reporting_dashboard");
        return (rootEl || document).querySelector(`canvas[data-chart="${chartName}"]`);
    }

    renderOverviewCharts() {
        this._destroyCharts();
        if (!window.Chart || !this.state.dashboard || this.state.activeTab !== "overview") {
            return;
        }
        const { charts } = this.state.dashboard;

        const monthlyCanvas = this._getCanvas("monthlyChart");
        if (monthlyCanvas) {
            const rows = charts.monthly || [];
            this._charts.push(new window.Chart(monthlyCanvas.getContext("2d"), {
                type: "bar",
                data: {
                    labels: rows.map((r) => r.month_key),
                    datasets: [
                        { label: "Delivered", data: rows.map((r) => r.delivered_only), backgroundColor: "#5B8DEF", stack: "s1" },
                        { label: "Opened", data: rows.map((r) => r.opened), backgroundColor: "#7C3F96", stack: "s1" },
                        { label: "Bounced", data: rows.map((r) => r.bounced), backgroundColor: "#E06C75", stack: "s1" },
                        { label: "Cancelled / Error", data: rows.map((r) => r.canceled), backgroundColor: "#9AA5B1", stack: "s1" },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true } },
                },
            }));
        }

        const periodCanvas = this._getCanvas("periodChart");
        if (periodCanvas) {
            const pc = charts.period_compare || { labels: [], current: [], previous: [] };
            this._charts.push(new window.Chart(periodCanvas.getContext("2d"), {
                type: "bar",
                data: {
                    labels: pc.labels,
                    datasets: [
                        { label: "Current Period (N)", data: pc.current, backgroundColor: "#7C3F96" },
                        { label: "Previous Period (N-1)", data: pc.previous, backgroundColor: "#CBD2D9" },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { y: { beginAtZero: true } },
                },
            }));
        }

        const cohortCanvas = this._getCanvas("cohortChart");
        if (cohortCanvas) {
            const cohorts = charts.by_cohort || [];
            this._charts.push(new window.Chart(cohortCanvas.getContext("2d"), {
                type: "bar",
                data: {
                    labels: cohorts.map((c) => c.cohort),
                    datasets: [
                        { label: "Delivered", data: cohorts.map((c) => c.delivered), backgroundColor: "#5B8DEF" },
                        { label: "Opened", data: cohorts.map((c) => c.opened), backgroundColor: "#7C3F96" },
                        { label: "Clicked", data: cohorts.map((c) => c.clicked), backgroundColor: "#2FB380" },
                        { label: "App Registered", data: cohorts.map((c) => c.registered), backgroundColor: "#F59E0B" },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { y: { beginAtZero: true } },
                },
            }));
        }

        const languageCanvas = this._getCanvas("languageChart");
        if (languageCanvas) {
            const langs = charts.by_language || [];
            this._charts.push(new window.Chart(languageCanvas.getContext("2d"), {
                type: "bar",
                data: {
                    labels: langs.map((l) => l.language),
                    datasets: [
                        { label: "Delivered", data: langs.map((l) => l.delivered), backgroundColor: "#5B8DEF" },
                        { label: "Opened", data: langs.map((l) => l.opened), backgroundColor: "#7C3F96" },
                        { label: "Clicked", data: langs.map((l) => l.clicked), backgroundColor: "#2FB380" },
                        { label: "App Registered", data: langs.map((l) => l.registered), backgroundColor: "#F59E0B" },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { y: { beginAtZero: true } },
                },
            }));
        }
    }

    toStr(val) {
        return val === false || val === null || val === undefined ? "" : String(val);
    }

    prevOffset(page) {
        return Math.max(0, (page?.offset || 0) - (page?.limit || 25));
    }

    pageEnd(page) {
        return Math.min(page?.total || 0, (page?.offset || 0) + (page?.limit || 25));
    }

    formatDelta(val) {
        if (val === null || val === undefined) {
            return "—";
        }
        return `${val > 0 ? "+" : ""}${val}%`;
    }

    deltaClass(val, invert = false) {
        if (val === null || val === undefined || val === 0) {
            return "text-muted";
        }
        const good = invert ? val < 0 : val > 0;
        return good ? "text-success fw-semibold" : "text-danger fw-semibold";
    }

    openRecord(model, resId) {
        if (!resId) {
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: resId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openAction(xmlid) {
        this.action.doAction(xmlid);
    }

    async downloadCsv(section) {
        const search = section === "recipients"
            ? (this.state.recipientsPage.search || "")
            : (this.state.campaignsPage.search || "");
        const res = await this.orm.call("drip.reporting.dashboard", "export_report_csv", [
            this._cleanFilters(),
            section,
            search,
        ]);
        const binStr = atob(res.content_b64);
        const bytes = new Uint8Array(binStr.length);
        for (let i = 0; i < binStr.length; i++) {
            bytes[i] = binStr.charCodeAt(i);
        }
        const blob = new Blob([bytes], { type: "text/csv;charset=utf-8;" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = res.filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
    }
}

registry.category("actions").add("pipeline_email_marketing.reporting_dashboard", DripReportingDashboard);
