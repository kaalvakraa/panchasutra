/**
 * Panchasutra daily email relay (Google Apps Script, runs in the owner's Google account).
 *
 * Two senders hand the end-of-day summary to this script:
 *   - "pc":    the Panchasutra app on the owner's own PC (richer: broker data and paper trading);
 *   - "cloud": the GitHub Actions job ".github/workflows/daily-eod.yml" (runs even when the PC is off).
 * The script emails at most ONE summary per trading day: the first one it receives wins, and the
 * GitHub job checks first, so nothing is ever sent twice. Every evening at about 22:30 IST a watchdog
 * checks that today's summary went out; if not, it emails an alert saying what each sender last
 * reported. Net result: on every NSE trading day the recipient gets either the summary or an alert.
 *
 * Setup (once): see README.md in this folder.
 * Secrets: the relay token lives only in this script's properties, in the GitHub secret
 * PS_RELAY_TOKEN and (optionally) in the owner's Panchasutra Settings. Never commit it.
 */

const DEFAULT_RECIPIENTS = 'investinmodi@gmail.com';   // change in Script properties: RECIPIENTS
const TZ = 'Asia/Kolkata';
const SENDER_NAME = 'Panchasutra';
const KEEP_DAYS = 45;                 // how long per-day records are kept
const PC_GRACE_MINUTES = 45;          // the cloud job waits for a PC that reported within this window

// ---------- entry points ----------

/** Run once from the editor (select "setup", press Run). Safe to run again. */
function setup() {
  const p = props_();
  if (!p.getProperty('RELAY_TOKEN')) {
    p.setProperty('RELAY_TOKEN', (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, ''));
  }
  if (!p.getProperty('RECIPIENTS')) p.setProperty('RECIPIENTS', DEFAULT_RECIPIENTS);
  ScriptApp.getProjectTriggers()
    .filter(function (t) { return t.getHandlerFunction() === 'watchdog'; })
    .forEach(function (t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger('watchdog').timeBased().everyDays(1).atHour(22).nearMinute(30).inTimezone(TZ).create();
  Logger.log('Relay token (put it in the GitHub secret PS_RELAY_TOKEN): ' + p.getProperty('RELAY_TOKEN'));
  Logger.log('Emails go to: ' + p.getProperty('RECIPIENTS'));
  Logger.log('Watchdog: every day at about 22:30 IST.');
}

/** Run from the editor to check that this account can send the email. */
function testEmail() {
  send_('Panchasutra relay test', 'If you can read this, the Panchasutra relay can send your daily email.');
  Logger.log('Test email sent to ' + recipients_());
}

/** A plain page so the owner can open the web app link and see it is alive. Reveals nothing. */
function doGet() {
  return ContentService.createTextOutput('Panchasutra relay is running.');
}

/**
 * JSON body: {token, kind, date, source, run_id, subject, text, html, attachments, inline,
 *             partial, force, stage, note, coverage, holidays, special}
 * kind: "check"   -> today's state: summary_sent, sent_by, pc / cloud last report, pc_active, trading_day
 *       "status"  -> record a progress note from a sender (also refreshes the holiday list)
 *       "summary" -> send today's summary unless one already went out (force: true resends).
 *                    Reply: sent = whether THIS call sent an email; summary_sent = whether today's has gone out.
 *       "test"    -> send a test email (no once-a-day rule)
 */
function doPost(e) {
  var req;
  try {
    req = JSON.parse(e && e.postData ? e.postData.contents : '');
  } catch (err) {
    return json_({ ok: false, error: 'bad_json' });
  }
  var token = props_().getProperty('RELAY_TOKEN');
  if (!token || !safeEqual_(String(req.token || ''), token)) return json_({ ok: false, error: 'bad_token' });
  var date = String(req.date || today_());
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return json_({ ok: false, error: 'bad_date' });

  var lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) return json_({ ok: false, error: 'busy' });
  try {
    if (req.holidays || req.special) saveCalendar_(req.holidays, req.special);
    var out;
    switch (req.kind) {
      case 'check':   out = merge_({ ok: true, trading_day: isTradingDay_(date) }, state_(date)); break;
      case 'status':  saveStatus_(date, req); out = merge_({ ok: true }, state_(date)); break;
      case 'summary': out = sendSummary_(date, req); break;
      case 'test':
        send_(req.subject || 'Panchasutra test email', req.text || 'The relay works.', req.html, req.attachments, req.inline);
        out = { ok: true, sent: true };
        break;
      default: out = { ok: false, error: 'bad_kind' };
    }
    prune_();
    return json_(out);
  } catch (err) {
    return json_({ ok: false, error: 'failed', detail: String(err).slice(0, 300) });
  } finally {
    lock.releaseLock();
  }
}

/** Daily, about 22:30 IST (installed by setup). Emails an alert if a trading day passed without a summary. */
function watchdog() {
  var date = today_();
  var p = props_();
  if (!isTradingDay_(date)) return;
  if (p.getProperty('SENT_' + date) || p.getProperty('ALERT_' + date)) return;
  var s = state_(date);
  var lines = [
    'No end-of-day summary was sent today (' + date + ').',
    '',
    'Your PC:     ' + describe_(s.pc),
    'Cloud job:   ' + describe_(s.cloud),
    '',
    'What to check:',
    '- GitHub: Actions tab -> "Daily end-of-day email" -> today\'s runs (and that Actions minutes are not used up).',
    '- Your PC: was Panchasutra running (or in the tray) this evening?',
    '- Run the GitHub workflow by hand ("Run workflow") to send today\'s summary now.'
  ];
  var age = calendarAgeDays_();
  if (age === null || age > 14) {
    lines.push('', 'Note: the NSE holiday list here has not been refreshed for ' +
      (age === null ? 'a long time' : age + ' days') + '. If today was a market holiday, ignore this email.');
  }
  send_('Panchasutra · No end-of-day summary today · ' + date, lines.join('\n'));
  p.setProperty('ALERT_' + date, new Date().toISOString());
}

// ---------- the once-a-day rule ----------

function sendSummary_(date, req) {
  var p = props_();
  var key = 'SENT_' + date;
  if (p.getProperty(key) && !req.force) {
    return merge_({ ok: true, sent: false, reason: 'already_sent' }, state_(date));
  }
  if (!req.subject || !(req.text || req.html)) return { ok: false, error: 'empty' };
  if (MailApp.getRemainingDailyQuota() < 1) return { ok: false, error: 'quota' };
  send_(req.subject, req.text, req.html, req.attachments, req.inline);
  p.setProperty(key, JSON.stringify({
    source: String(req.source || '?'), run_id: String(req.run_id || ''), at: new Date().toISOString(), partial: !!req.partial
  }));
  saveStatus_(date, { source: req.source, stage: 'sent', note: req.partial ? 'partial' : '' });
  return { ok: true, sent: true };
}

function state_(date) {
  var p = props_();
  var sent = parse_(p.getProperty('SENT_' + date));
  var pc = parse_(p.getProperty('STATUS_' + date + '_pc'));
  var cloud = parse_(p.getProperty('STATUS_' + date + '_cloud'));
  return {
    summary_sent: !!sent,
    sent_by: sent ? sent.source : null,
    sent_at: sent ? sent.at : null,
    pc: pc,
    cloud: cloud,
    pc_active: !!(pc && minutesSince_(pc.at) <= PC_GRACE_MINUTES)
  };
}

function saveStatus_(date, req) {
  var src = req.source === 'pc' ? 'pc' : 'cloud';
  props_().setProperty('STATUS_' + date + '_' + src, JSON.stringify({
    at: new Date().toISOString(),
    stage: String(req.stage || '').slice(0, 60),
    note: String(req.note || '').slice(0, 300),
    coverage: String(req.coverage || '').slice(0, 40)
  }));
}

// ---------- calendar ----------

function saveCalendar_(holidays, special) {
  var p = props_();
  if (Array.isArray(holidays)) {
    var list = holidays.map(String).filter(function (d) { return /^\d{4}-\d{2}-\d{2}$/.test(d); });
    if (list.length) {
      p.setProperty('HOLIDAYS', JSON.stringify(list.slice(0, 400)));
      p.setProperty('CAL_UPDATED', new Date().toISOString());
    }
  }
  if (special && typeof special === 'object') {
    var keep = {};
    Object.keys(special).forEach(function (d) { if (/^\d{4}-\d{2}-\d{2}$/.test(d)) keep[d] = 1; });
    p.setProperty('SPECIAL', JSON.stringify(keep));
  }
}

function isTradingDay_(date) {
  var p = props_();
  var special = parse_(p.getProperty('SPECIAL')) || {};
  if (special[date]) return true;
  var dow = Number(Utilities.formatDate(new Date(date + 'T12:00:00+05:30'), TZ, 'u')); // 1 = Mon ... 7 = Sun
  if (dow >= 6) return false;
  var hol = parse_(p.getProperty('HOLIDAYS')) || [];
  return hol.indexOf(date) < 0;
}

function calendarAgeDays_() {
  var at = props_().getProperty('CAL_UPDATED');
  return at ? Math.floor(minutesSince_(at) / 1440) : null;
}

// ---------- helpers ----------

function send_(subject, text, html, attachments, inline) {
  var msg = { to: recipients_(), subject: String(subject).slice(0, 250), body: text || ' ', name: SENDER_NAME };
  if (html) msg.htmlBody = html;
  var files = (attachments || []).map(blob_);
  if (files.length) msg.attachments = files;
  if (inline && inline.length) {
    msg.inlineImages = {};
    inline.forEach(function (a) { msg.inlineImages[String(a.cid)] = blob_(a); });
  }
  MailApp.sendEmail(msg);
}

function blob_(a) {
  return Utilities.newBlob(Utilities.base64Decode(String(a.base64 || '')), a.mime || 'application/octet-stream', a.name || 'file');
}

function recipients_() { return props_().getProperty('RECIPIENTS') || DEFAULT_RECIPIENTS; }
function props_() { return PropertiesService.getScriptProperties(); }
function today_() { return Utilities.formatDate(new Date(), TZ, 'yyyy-MM-dd'); }
function parse_(s) { try { return s ? JSON.parse(s) : null; } catch (e) { return null; } }
function minutesSince_(iso) { return (Date.now() - new Date(iso).getTime()) / 60000; }
function merge_(a, b) { Object.keys(b).forEach(function (k) { a[k] = b[k]; }); return a; }

function describe_(st) {
  if (!st) return 'no report received today';
  var t = Utilities.formatDate(new Date(st.at), TZ, 'HH:mm');
  return 'last report at ' + t + ' IST: ' + (st.stage || '?') + (st.coverage ? ' (' + st.coverage + ')' : '') + (st.note ? ' - ' + st.note : '');
}

function safeEqual_(a, b) {
  if (a.length !== b.length) return false;
  var diff = 0;
  for (var i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function prune_() {
  var p = props_();
  var cutoff = Utilities.formatDate(new Date(Date.now() - KEEP_DAYS * 86400000), TZ, 'yyyy-MM-dd');
  p.getKeys().forEach(function (k) {
    var m = /^(SENT|ALERT|STATUS)_(\d{4}-\d{2}-\d{2})/.exec(k);
    if (m && m[2] < cutoff) p.deleteProperty(k);
  });
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
