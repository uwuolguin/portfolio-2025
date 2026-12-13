/* global posthog */ // created at runtime by the loader below (window.posthog); tells ESLint it exists
// =============================================================================
// posthog-init.js — PostHog product analytics for every frontend page
//
// Loaded from each page's <head>:
//   <script src="../0-shared-components/analytics/posthog-init.js"></script>
//
// The PostHog project key below is committed on purpose. phc_ keys are public,
// write-only project tokens: every site using PostHog exposes it in the
// browser (Inspect → Sources), so hiding it in a secret or cookie adds nothing.
// Abuse is handled elsewhere:
//   - nginx /ingest proxy (k8s/10-nginx.yaml): Origin allowlist (only this
//     domain) + per-IP rate limit
//   - PostHog billing cap: worst case analytics stop for the month, no bill
// Real secrets (JWT SECRET_KEY, Resend key, SSH key, phx_ personal API keys)
// never reach the browser and stay in Kubernetes / GitHub Actions secrets.
// =============================================================================

// ── Loader (from PostHog → Settings → Project → Set up manually → HTML) ─────
// How it runs, in order:
//   1. This file runs from the page <head>. The loader line below runs at once
//      and creates a stub window.posthog: fake methods (init, capture...) that
//      only queue calls until the real SDK arrives.
//   2. posthog.init(...) further down calls the stub's init, which:
//        - builds  "/ingest" + "/static/array.js"  (api_host from our config;
//          the .replace(".i.posthog.com", ...) finds nothing in "/ingest")
//        - inserts <script async src="/ingest/static/array.js"> right before
//          the first <script> on the page (async: the page doesn't wait)
//        - queues our key + config
//   3. The browser downloads /ingest/static/array.js → nginx block 1
//      (/ingest/static/) → us-assets.i.posthog.com. That file is the real SDK.
//   4. The real SDK runs, reads the queue, does the real init and replaces
//      the stub.
//   5. From then on the SDK talks to PostHog through /ingest/... (config,
//      feature flags, event POSTs: pageviews, clicks, custom events)
//      → nginx block 2 (/ingest/) → us.i.posthog.com, which stores the events.
//
// In short, in nginx:
//   /ingest/static/ → downloads PostHog's code (array.js, later recorder.js...)
//   /ingest/        → traffic that code generates (config + our events)
//
// `!function(t,e){...}(document, window.posthog||[])` is an IIFE: the `!` makes
// JS parse the function as an expression so the `(...)` after it calls it
// immediately (t = document, e = window.posthog or a new []). Same as
// (function(t,e){...})(...). Its variables stay private to the function.
!function(t,e){var o,n,p,r;e.__SV||(window.posthog && window.posthog.__loaded)||(window.posthog=e,e._i=[],e.init=function(i,s,a){function g(t,e){var o=e.split(".");2==o.length&&(t=t[o[0]],e=o[1]),t[e]=function(){t.push([e].concat(Array.prototype.slice.call(arguments,0)))}}p||((p=t.createElement("script")).type="text/javascript",p.crossOrigin="anonymous",p.async=!0,p.src=s.api_host.replace(".i.posthog.com","-assets.i.posthog.com")+"/static/array.js",p.onerror=function(){p=null},(r=t.getElementsByTagName("script")[0]).parentNode.insertBefore(p,r));var u=e;for(void 0!==a?u=e[a]=[]:a="posthog",u.people=u.people||[],Object.defineProperty(u,"toString",{configurable:!0,enumerable:!0,writable:!0,value:function(t){var e="posthog";return"posthog"!==a&&(e+="."+a),t||(e+=" (stub)"),e}}),Object.defineProperty(u.people,"toString",{configurable:!0,enumerable:!0,writable:!0,value:function(){return u.toString(1)+".people (stub)"}}),o="Fd Ld Nd jd zd Wd init Cv Tv mv bv Av Th $v Rv vv Nv jv qv Bv zv Hv capture qu getExtension Mv ko Sv xv calculateEventProperties Gv Jv register register_once register_for_session unregister unregister_for_session Kv pv Zv getFeatureFlag getFeatureFlagPayload getFeatureFlagResult getAllFeatureFlags isFeatureEnabled reloadFeatureFlags updateFlags updateEarlyAccessFeatureEnrollment getEarlyAccessFeatures on onFeatureFlags onSurveysLoaded onSessionId getSurveys getActiveMatchingSurveys onActiveMatchingSurveysChanged renderSurvey displaySurvey cancelPendingSurvey canRenderSurvey canRenderSurveyAsync gv Yv identify setPersonProperties unsetPersonProperties group resetGroups setPersonPropertiesForFlags resetPersonPropertiesForFlags setGroupPropertiesForFlags resetGroupPropertiesForFlags reset Xv shutdown setIdentity clearIdentity get_distinct_id getGroups get_session_id get_session_replay_url alias set_config startSessionRecording stopSessionRecording sessionRecordingStarted captureException addExceptionStep captureLog startExceptionAutocapture stopExceptionAutocapture loadToolbar get_property getSessionProperty Wv Fv createPersonProfile setInternalOrTestUser Vv Qd Gd opt_in_capturing opt_out_capturing Jd has_opted_in_capturing has_opted_out_capturing get_explicit_consent_status is_capturing clear_opt_in_out_capturing tf Ov debug Mh ul getPageViewId captureTraceFeedback captureTraceMetric uv".split(" "),n=0;n<o.length;n++)g(u,o[n]);e._i.push([i,s,a])},e.__SV=1)}(document,window.posthog||[]);
// ─────────────────────────────────────────────────────────────────────────────

posthog.init('phc_yEgTirzre5m9zx29ZQX2uVomXWLw2DSdsBGztLtQLEGv', {
  // Events and SDK files go through our nginx proxy, not straight to PostHog.
  // /ingest/static/* → us-assets.i.posthog.com, /ingest/* → us.i.posthog.com
  api_host: '/ingest',
  // Links inside PostHog's toolbar still point at the real PostHog app.
  ui_host: 'https://us.posthog.com',
  // Behaviour version from the snippet (pageview capture, autocapture rules...).
  defaults: '2026-08-30',
  // Anonymous visitors don't create person profiles; only identified users do.
  person_profiles: 'identified_only',
});