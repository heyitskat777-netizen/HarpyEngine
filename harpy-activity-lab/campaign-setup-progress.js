function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

const group = "campaign-setup-session-zero";
const plan = "campaign-setup-plan";
const sheets = "campaign-setup-sheets";
const intro = "campaign-setup-intro";
const ai = "campaign-setup-ai";
const ranks = "campaign-setup-enrollment-status";
const input = "campaign-setup-input";

export function workflow(state) {
  const progress = state.setup_progress;
  const started = progress.introduction !== "unopened";
  // intro_scene_flow also exists on saved day-based setups. Only the actual
  // opening flag distinguishes the one-scene workflow.
  const single = state.opening?.single_intro_scene ?? state.single_intro_scene ?? false;
  const bible = state.campaign_bible;
  // Non-reviewers always receive awaiting_review after close, even after an
  // offer. The private proposal is never evidence for a Pilot's assignment.
  const review = bible && !["awaiting_close", "awaiting_review", "ready"].includes(bible.status);
  const briefing = state.first_briefing;
  const prepareOffer = bible?.status === "ready" && briefing?.ready && !briefing.offered;
  const facilitator = state.member_names?.[state.facilitator] ?? "the assigned facilitator";
  const operator = state.bot_managed ? facilitator : "the appointed Handler";
  const {attached, required} = progress.pilot_sheets;
  const {active, registered} = progress.ai_sheets;
  const ownSheet = state.sheets?.[state.viewer];
  const ownApproval = state.can_approve_plan && !state.own_plan_approval;
  const handlerStep = state.bot_managed ? "Waiting for the configured Handler to be ready."
    : state.handler_review?.status === "unassigned" ? "The campaign owner must assign a Facilitator."
      : !state.proposal ? "A Session Zero group member must file the Handler proposal."
      : state.approved || state.handler_review?.status === "approved"
        ? "A campaign administrator must appoint the approved Handler."
        : state.handler_review ? "The designated Facilitator must review the Handler proposal."
          : "The Session Zero group must approve the Handler proposal.";
  const phases = [
    {
      id:group, done:started || progress.group_filed && progress.handler_ready,
      title:progress.group_filed ? "Handler appointment pending" : "Session Zero group pending",
      dependency:progress.group_filed ? "Handler appointment" : "Group filing",
    },
    {
      id:plan, done:started || progress.plan === "approved",
      title:progress.plan === "filed" ? "Campaign plan awaiting approval" : "Campaign plan pending",
      dependency:progress.plan === "filed" ? "Facilitator approval" : "Plan filing",
    },
    {
      id:sheets, done:started || required > 0 && attached === required && active === registered,
      title:"Pilot sheets pending",
      dependency:!required ? "Pilot roster" : attached < required ? "Current pilot sheets" : "AI Pilot activation",
    },
    {
      id:intro, done:progress.introduction === "complete" && !review && !prepareOffer,
      title:prepareOffer ? "First mission offer pending" : review ? "Campaign bible pending"
        : started ? "Cadre introduction under way" : "Cadre introduction ready",
      dependency:started ? (single ? "Intro scene and review" : "Introduction days") : "Approved setup",
    },
  ];
  const current = phases.find(stage => !stage.done);
  const notices = [];
  let action;
  if (!phases[0].done) {
    if (!progress.group_filed) {
      notices.push(state.can_set_group ? "File the Session Zero group to begin." : "Waiting for the setup organizer to file the Session Zero group.");
    } else {
      notices.push(handlerStep);
    }
    if (state.can_set_group || state.handler_review?.can_decide || state.can_appoint || state.appointed === state.viewer ||
        state.in_group && progress.group_filed && !state.bot_managed) {
      action = {label:"Open Session Zero", target:group};
    }
  } else if (!started) {
    if (state.appointed && ["unfiled", "draft"].includes(state.profile?.sheet?.status)) {
      notices.push("The appointed Handler still needs to activate their sheet.");
      if (state.appointed === state.viewer) action = {label:"Open Handler enrollment", target:group};
    }
    if (!phases[1].done) {
      notices.push(progress.plan === "filed"
        ? (ownApproval ? "The campaign plan is ready for your approval."
          : state.facilitator ? "Waiting for " + facilitator + " to approve the campaign plan."
          : "The campaign plan is waiting for a facilitator appointment.")
        : (state.can_edit_plan ? "File the campaign plan for approval." : "Waiting for the Session Zero group to file its plan."));
      if (ownApproval || state.can_edit_plan && (progress.plan === "unfiled" || !state.facilitator)) {
        action = {label:ownApproval ? "Review the campaign plan" : "Open the group worksheet", target:plan};
      }
    }
    if (attached < required) {
      const missing = required - attached;
      notices.push(missing === 1 ? "One pilot needs to attach a current sheet." : missing + " pilots need to attach current sheets.");
      if (!action && state.is_pilot && ownSheet && ownSheet !== "attached") {
        action = progress.can_attach_sheet
          ? {label:"Open pilot sheets", target:sheets}
          : {label:"Open Pilot Profile", target:"profile"};
      }
    }
    const status = state.enrollment_status;
    if (attached < required || active < registered) {
      if (status?.waiting) notices.push(status.waiting);
      if (!action && (status?.pilots?.length || status?.late_wings?.length)) {
        action = {label:"Open Enrollment Status", target:ranks};
      }
    }
    if (active < registered) {
      const pending = registered - active;
      notices.push(pending === 1 ? "One registered AI pilot is awaiting activation." : pending + " registered AI pilots are awaiting activation.");
      if (!action && state.ai_enrollment?.can_control) action = {label:"Open AI Pilot dossiers", target:plan};
    }
    if (current?.id === intro) {
      notices.push(state.can_open_introduction ? "Prepare the Cadre introduction to open the scene." : "Waiting for " + operator + " to open the Cadre introduction.");
      if (state.can_open_introduction) action = {label:"Open introduction setup", target:intro};
    }
  } else if (current?.id === intro) {
    if (prepareOffer) {
      notices.push(briefing.review ? "Review the selected Pilots and offer the approved briefing once."
        : "The private bible is reviewed. Prepare the first mission briefing and choose the invited Pilots.");
      notices.push("Only share briefing details cleared for the selected Pilots.");
    } else if (review) {
      const next = {
        blocked:"The facilitator needs to check the campaign bible requirements.",
        queued:"The introductory scene is closed. The first proposal is queued.",
        running:"Preparing the campaign bible. The first offer waits for review.",
        unavailable:"The proposal could not be prepared. The facilitator can retry.",
        retry:"The last attempt stopped. The facilitator can retry.",
        draft:"Review the private proposal before the Handler offers a mission.",
      };
      notices.push(bible.reason || next[bible.status] || "Review status unavailable. Refresh Campaign Setup.");
    } else if (state.intro_advance_blocker) notices.push(state.intro_advance_blocker);
    else if (state.can_file_introduction) notices.push("File the introduction in Scenes to begin roleplay.");
    else if (single) notices.push("Open Scenes to suggest closure. The scene host can end and archive the introduction.");
    else if (state.can_advance_introduction) notices.push("Advance the introductory day when ready.");
    else notices.push("Waiting for " + operator + " to advance the introduction.");
    if (bible && !bible.consent) notices.push("Review your own source permissions in the introduction.");
    if (bible || state.introduction_room || state.can_file_introduction || state.can_advance_introduction) {
      action = {label:prepareOffer ? "Open first mission briefing" : review ? "Check campaign bible" : "Open Cadre introduction", target:intro};
    }
  } else if (bible?.status === "awaiting_review") {
    notices.push("The intro is closed. Check Missions or your Inbox for an invitation. Only invited Pilots can answer.");
    if (bible.consent === false) action = {label:"Review my source permissions", target:intro};
  } else if (bible?.status === "ready") {
    notices.push(briefing?.offered ? "The first mission offer is filed. Check Missions for responses and the next step."
      : "The private bible is reviewed. Check Missions for the first offer and outstanding requirements.");
  } else {
    notices.push("Check the Mission Desk for offers and remaining requirements. Each invited Pilot answers independently.");
  }
  return {phases, current, notices, action};
}

export function mountCampaignSetupProgress(panel, context, openProfile) {
  const progress = panel.querySelector("#campaign-setup-progress");
  let scope;
  let aiState;
  const choices = new Map();

  function find(id) {
    return panel.querySelector("#" + id);
  }

  function open(id, {scroll = true, expand = true} = {}) {
    const section = find(id);
    if (!section || section.hidden) return;
    const details = section.querySelector(":scope > .setup-disclosure");
    if (details && expand) {
      choices.set(id, true);
      details.open = true;
    }
    const target = details?.querySelector("summary") ?? section.querySelector("h3");
    if (target) {
      if (!details) target.tabIndex = -1;
      target.focus({preventScroll:true});
    }
    if (scroll) section.scrollIntoView({block:"start"});
  }

  function stamp(section, value, marked = false) {
    const badge = section.querySelector(":scope > details > summary .file-stamp");
    if (!badge) return;
    badge.textContent = value;
    badge.hidden = !value;
    badge.dataset.condition = marked ? "marked" : "";
  }

  function render(state, previousFocus) {
    progress.hidden = !state?.setup_progress;
    if (progress.hidden) return;
    const identity = context();
    if (scope !== identity) {
      scope = identity;
      choices.clear();
    }
    const {phases, current, notices, action} = workflow(state);
    const count = phases.filter(stage => stage.done).length;
    const heading = element("div", undefined, "setup-progress-heading");
    heading.append(element("h3", current?.title ?? "Setup complete"),
      element("span", count + " of " + phases.length + " complete", "file-stamp"));
    progress.replaceChildren(heading);
    if (notices.length) {
      const text = element("ul", undefined, "setup-progress-notices");
      for (const notice of notices) text.append(element("li", notice));
      progress.append(text);
    }
    if (action) {
      const button = element("button", action.label, "primary");
      button.type = "button";
      button.addEventListener("click", () => action.target === "profile" ? openProfile() : open(action.target));
      progress.append(button);
    }

    for (const section of panel.querySelectorAll("#campaign-setup-panels .campaign-setup-section[id]")) {
      const {id} = section;
      const phase = phases.find(stage => stage.id === id);
      const isCurrent = phase && phase === current;
      let details = section.querySelector(":scope > .setup-disclosure");
      if (!details) {
        const title = section.querySelector(":scope > h3");
        if (!title) continue;
        details = element("details", undefined, "setup-disclosure");
        const summary = element("summary");
        const content = element("div", undefined, "setup-disclosure-content");
        const dependency = element("span", undefined, "setup-dependency");
        dependency.hidden = true;
        title.replaceChildren(element("span", title.textContent), element("span", undefined, "file-stamp"), dependency);
        summary.append(title);
        content.append(...section.childNodes);
        details.append(summary, content);
        section.append(details);
        summary.addEventListener("click", () => {
          if (scope === context()) choices.set(id, !details.open);
        });
      }
      const expanded = choices.get(id) ?? Boolean(isCurrent);
      details.open = expanded;
      const condition = phase?.done ? "Done" : isCurrent ? "Current" : phase ? "Waiting"
        : id === ai && aiState?.scope === scope ? aiState.label
        : id === input ? (state.input_status?.[state.viewer] === "filed" ? "Filed" : "Optional")
        : "";
      stamp(section, condition, phase?.done || isCurrent);
      const dependency = details.querySelector(".setup-dependency");
      dependency.textContent = phase && !phase.done && !isCurrent ? phase.dependency : "";
      dependency.hidden = !dependency.textContent;
    }
    if (previousFocus && document.activeElement === document.body &&
      document.documentElement.dataset.activityFolder === "campaign-setup") {
      open(previousFocus, {scroll:false, expand:false});
    }
  }

  function showAI(value) {
    const section = find(ai);
    if (!section) return;
    const enabled = value.policy?.enabled ?? value.ai_on;
    const label = value.configured
      ? (enabled === true ? "On" : enabled === false ? "Off" : "Configured")
      : "Provider setup needed";
    aiState = {scope:context(), label};
    stamp(section, label);
  }

  return {render, open, showAI, context};
}
