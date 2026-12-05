// Tiny i18n. One table, English. Every user-facing string has a name and lives
// in one file, which is what makes another language a pack of the same names
// rather than a search through the screens (see `t` below).
import { useSyncExternalStore } from 'react';
import { onPacks, pack, packsVersion } from './lang';

const en = {
  planeUnavailable: 'Board unavailable',
  planePeerLocalOnly: 'Update the gateway and the computer hosting this board to view it here. Its address only works on that computer.',
  planeGatewayUnavailable: "This gateway cannot show another computer's board. Open it directly in Plane.",
  // common
  cancel: 'Cancel', save: 'Save', delete: 'Delete', remove: 'Remove', error: 'Something went wrong', none: 'None',
  choose: 'choose', unlimited: 'unlimited',
  // pair
  pairStep: 'STEP 1 / 2', pairTitle: 'Connect your computer', pairAddTitle: 'Add a computer',
  pairSubtitle: 'Run this in a terminal on your computer, then scan the code.',
  pairTapScan: 'Tap to scan QR', pairManual: 'MANUAL ENTRY', pairConnect: 'Connect', pairManualBtn: 'Enter IP and token',
  pairTailscale: 'Connection only over your Tailscale network',
  pairBadCode: 'Unrecognized code', pairBadCodeBody: 'This is not a divan pairing code.',
  // chats
  retryHistory: 'Retry history', historyNoProgress: 'History page made no progress. Try again.',
  couldNotLoadHistory: 'Could not load the chat', loadArchiveFailed: 'Could not load the archive',
  loadOlder: 'Load older messages', loadingOlder: 'Loading older messages…',
  loadArchive: 'Load older archived chats', loadingArchive: 'Loading archive…',
  archiveSearchScope: 'Search covers loaded chats. Load older archive pages to search further.',
  chats: 'Chats', search: 'Search', archive: 'Archive', archiveOn: 'Archive shown', ungrouped: 'Daily', computer: 'Computer',
  active: '{n} active', connecting: 'connecting', unauthorized: 'no access', offline: 'offline',
  noChats: 'No chats yet', cantConnect: "Can't reach the computer", noAccess: 'Access denied', noAccessHint: 'This token was revoked or is wrong. Pair again from Settings → Add computer.',
  hintNew: 'Tap the pen: a chat opens with your defaults. Long-press to choose settings.',
  hintOffline: 'Check that the daemon is running and Tailscale is on.',
  running: 'Running…', emptyChat: 'Empty chat', awaiting: 'Approval pending', now: 'now', yesterday: 'Yesterday',
  pin: 'Pin', unpin: 'Unpin', rename: 'Rename', chatName: 'Chat name', moveToGroup: 'Move to group',
  archiveAction: 'Archive', unarchive: 'Unarchive', deleteChat: 'Delete chat', deleteChatBody: 'History is deleted from the computer too.',
  noGroup: 'Daily', newGroup: '+ New group', newGroupTitle: 'New group', groupName: 'Group name',
  deleteGroup: 'Delete group', deleteGroupBody: 'Chats are kept; they only leave the group.', couldNotOpen: "Couldn't open",
  // new chat / settings sheet
  newChat: 'New chat', tool: 'TOOL', model: 'MODEL', effort: 'EFFORT', permMode: 'PERMISSION MODE', folder: 'Folder', group: 'Group',
  startChat: 'Start chat', couldNotStart: "Couldn't start", noFolders: 'No folders under the allowed roots.',
  bypassAuth: 'Authenticate for bypass mode',
  chatSettings: 'Chat settings', titleLabel: 'TITLE', limits: 'LIMITS', maxTurns: 'Max turns', maxBudget: 'Max $ / turn',
  budgetClaudeOnly: 'Budget is Claude-only', sessionInfo: 'Session: {id} · Total ${cost} · The session is kept when model/mode change.',
  notYet: 'not yet', couldNotSave: "Couldn't save",
  sendIntentUnknown: 'This pending message has an unconfirmed target. Edit its text or choose a setting to start a new send.',
  sendUnconfirmed: 'The computer did not confirm this message. Your draft is kept; try again.',
  sendFileMissing: 'Select {name} again to finish sending, or remove it from the draft.',
  cloudSpeechConsent: "Browser speech may send your audio to the browser maker's speech service. Allow cloud speech on this browser?",
  cloudSpeechAllow: 'Allow cloud speech',
  cloudSpeechBlocked: 'Cloud speech is off. You can allow it in Settings or use a local speech engine.',
  // chat
  // An empty chat opens on one of these, picked at random; `{name}` is
  // ", <name>" or nothing.
  hello1: "What's up{name}?", hello2: 'What are we building today{name}?', hello3: 'Where were we{name}?',
  hello4: "What's on your mind{name}?", hello5: 'Ready when you are{name}.', hello6: 'Where do we start{name}?',
  message: 'Message', noConnection: 'No connection', worksIn: 'Will work in {cwd}.\nTap the title to change model and mode.',
  notSent: "Couldn't send", noPermission: 'No permission', photosDenied: 'Photo access was not granted.', uploadFailed: 'Upload failed',
  lookAtFile: 'Look at the attached file.', allow: 'Allow', deny: 'Deny', allowSession: 'Always allow {tool} this session',
  pending: 'APPROVAL PENDING', danger: 'DANGEROUS COMMAND', allowed: 'ALLOWED', allowedSession: 'ALLOWED FOR SESSION', denied: 'DENIED', expired: 'EXPIRED',
  errorPrefix: 'Error: ', empty: '(empty)', passed: 'passed', stopped: 'stopped',
  dictationBusy: 'The computer is still busy. That phrase was not transcribed; wait a moment and say it again.',
  dictationExpired: 'The computer ran out of time transcribing that phrase. Say it again in a shorter phrase.',
  photos: 'Photos', camera: 'Camera', video: 'Video', file: 'File', voiceMessage: 'Voice message', noTranscript: 'No transcript (transcription is off on the computer)', noSpeech: 'No speech detected', recording: 'Recording…', micDenied: 'Microphone access was not granted.', transcribing: 'Transcribing…',
  chatMenu: 'Chat', chatSettingsItem: 'Chat settings', moreSettings: 'Folder, group, limits…', modelSheetTitle: 'Model & mode', appliesNow: 'Applies immediately. Model and mode changes keep the session; each tool keeps its own session.',
  loginDone: 'Done',
  poolGeneralThreshold: 'General threshold',
  poolGeneralThresholdHint: 'Changing the general threshold leaves named window overrides unchanged. With the pool on, the computer tries another eligible sign-in of the same tool when a limit is reached. A reserve may move it earlier; if none is available, the chat waits or stops. Set window overrides, order and overage policy on the phone.',
  poolWindowThreshold: '{window} override: {value}%',
  accounts: 'Accounts', accountsHint: 'Each account keeps its own login on the computer. Tap to make it the default for new chats; long-press to remove.',
  addAccount: 'Add {p} account', notSignedIn: 'Not signed in', signIn: 'Sign in', signOut: 'Sign out',
  errBadCode: 'That is not the authorization code. Open the sign-in page again.',
  errStoreBusy: 'GitHub is rate-limiting that computer. Try again in a while.',
  errNeedsOwnAccount: 'This needs an account you added. On the computer’s own account its skills would be written into your own settings.',
  errNotAnAgent: 'That file is not an agent definition.', errUnknownAgent: 'That agent is not in the list.',
  errAgentKeep: 'That agent was not installed by this app, so it stays.',
  errKeyRequired: 'Paste the key first.', errUnknownMethod: 'That sign-in method is not available.',
  errDuplicateLabel: 'An account with that name already exists.',
  errEmptyLabel: 'Give the account a name.',
  accountOptions: 'Account', makeDefault: 'Make default', renameAccount: 'Rename',
  renameAccountTitle: 'New name', signOutBody: 'The computer signs out of this account. You can sign in again later.',
  signOutAccount: 'Sign out of this account?', deleteAccount: 'Delete account', loginBusy: 'A sign-in is already in progress. Finish it first.',
  copy: 'Copy', tapToCopy: 'Tap to copy',
  loginTypeThisCode: 'Type this code on the page',
  creatingAccount: 'Adding\u2026',
  pickMethod: 'Choose how this account signs in.', otherWay: 'Another way', continueBtn: 'Continue',
  mSubscription: 'Claude subscription', mSubscriptionBody: 'Sign in on a page that opens on the phone. Uses your subscription.',
  mConsole: 'Anthropic Console', mConsoleBody: 'Pay as you go. Billed to API usage instead of a subscription.',
  mSso: 'Company sign-in (SSO)', mSsoBody: 'Through your organisation’s identity provider.',
  mApiKey: 'API key', mApiKeyBody: 'Paste a key. No browser involved.',
  mDevice: 'ChatGPT with a one-time code', mDeviceBody: 'A page opens on the phone and you type the code it gives you.',
  mBrowserHere: 'Browser on that computer', mBrowserHereBody: 'Finishes by itself, if you are sitting at that computer.',
  keyTitle: 'API key', keyHint: 'The key is kept on the computer, not on the phone. It is tried once for real after you enter it.',
  keyPlaceholder: 'Paste the key', keyWarn: 'A key bills API usage, not your subscription.',
  errBadKey: 'That key did not work.',
  limFiveHour: '5-hour limit', limWeekAll: 'Weekly · all models', limWeekOpus: 'Weekly · Opus',
  limWeekSonnet: 'Weekly · Sonnet', limOverage: 'Extra usage',
  limResetsNow: 'resetting', limResetsIn: 'resets in {h}h {m}m',
  creatorLabel: 'Agent creator', creatorDesc: 'Asks what you want, then writes an agent for you.',
  addAgent: 'Add an agent',
  hermesAbout: 'One agent with {n} skills. It reads the right one for the job instead of improvising.',
  hStep1: 'Downloading its skills', hStep1b: '{n} of them, into this account',
  hStep2: 'Writing the agent', hStep2b: '{name}, as one agent that knows them',
  hStep3: 'Added to Agents', hStep3b: 'Tap it there to start a chat',
  installNamed: 'Install {name}', nSkills: '{n} skills', goToAgents: 'Done', goToAccounts: 'Add an account',
  hermesNeedsAccount: 'Hermes keeps its skills in the account you install it under. Add a Claude account first — on the computer’s own account they would land in your own settings.',
  installInto: 'Install into', agentsAccount: 'Agents in',
  hermesPickAccount: 'Pick the account to install into. On the computer’s own account Hermes’s skills would land in your own settings, so it will not install there.',
  hermesSource: 'From {repo}. Only text is downloaded and nothing is run. Its skills live in the account you install it under, never in the computer’s own settings.',
  orMakeYourOwn: 'Want something else? Tell the agent creator what you need and it writes one for you.',
  searchAgents: 'Search', allSources: 'All',
  installed: 'Installed', noStoreMatch: 'Nothing matches that.',
  agentStoreWarn: 'An agent definition is an instruction that runs with the tools on your computer. Only the open collections listed here can be installed.',
  removeAgent: 'Remove agent', removeAgentBody: 'The definition is deleted from the computer.',
  chatsTab: 'Chats', agentsTab: 'Agents', agentsHint: 'Tap an agent to start a chat with it. Agents are read from their definitions on the computer.',
  noAgents: 'No agents on this computer yet.', agentAdd: 'How to add one',
  agentAddBody: 'Put a markdown file with a name and description in the agents folder of the tool on that computer.',
  byFolder: 'By folder',
  loginRestart: 'Restart', loginCodeCaught: 'Code received', loginFinishing: 'Finishing the sign-in on the computer…',
  loginWebHint: 'Sign in and approve. The app reads the code itself — nothing to copy.',
  loginPickAccount: 'Sign in as {e} — the page starts signed out, so pick that account.',
  loginStrayed: 'This is no longer the sign-in page, so no code can come back.',
  loginReturn: 'Back to sign-in',
  loginOpenHere: 'Sign in',
  moveSignIn: 'Move a sign-in', moveFromAnother: 'Move from another computer',
  moveIntro: 'From a computer that is already signed in to this one. No browser needed here.',
  moveSource: 'Source', moveButton: 'Move to this computer',
  moveWarn: 'The sign-in is moved, not copied: one session cannot run on two computers. You will need to sign in again on the other computer afterwards.',
  moveNoHosts: 'No other computer is paired yet. Add one under Computers first.',
  moveNoAccounts: 'No signed-in account', moveLoadingHost: 'Reading accounts…',
  moveWorking: 'Moving the sign-in…', moveChecking: 'Checking that it works…',
  moveDone: 'Signed in', moveDoneBody: '{label} now uses this account. Sign in again on {host} when you need it there.',
  moveFailed: 'The sign-in did not work here', moveKeptSource: 'Nothing was changed on {host}.',
  moveConfirm: 'Move this sign-in?', moveConfirmBody: '{host} will be signed out of {label}.',
  copyUnauthorized: 'That computer refused this phone. Pair it again under Computers.',
  removeAccount: 'Remove account', removeAccountBody: 'The login is revoked on the computer and chats using it are released.',
  accountName: 'Account name', accountNameHint: 'e.g. Work, Second subscription',
  nameTaken: 'That name is taken',
  ranTools: 'Ran {n} commands', nFailed: '{n} failed',
  loginTitle: 'Sign in to {p}', loginOpen: 'Open the sign-in page', loginOpenAgain: 'Open the page again',
  loginPasteHint: 'The sign-in page opens with your address filled in — leave it open. Your e-mail has a sign-in link; opening it shows 6 digits. Type those 6 digits back on the sign-in page, approve, and it shows a long code. That long one is what you paste here.',
  loginCodeLabel: 'The long code the page shows at the end',
  wrongCodeTitle: 'That looks like the e-mailed code',
  wrongCodeBody: 'Those 6 digits go on the sign-in page you started on, not here. Type them there, approve, and the page gives you a long code — that is the one for this field.',
  sendAnyway: 'Send it anyway',
  loginCode: 'Paste the code', loginSubmit: 'Submit', loginDeviceHint: 'Open the page and enter this code. This screen continues on its own once you approve.',
  loginEmail: 'you@example.com', loginContinue: 'Continue', loginNewLink: 'New link',
  loginEmailHint: 'Which address is your Claude account on? The computer starts the sign-in with it, and the code is sent there.',
  loginWaiting: 'Waiting for approval…', loginOk: 'Signed in', loginFailed: 'Sign-in failed', tryAgain: 'Try again',
  cliMissing: '{p} CLI is not installed on this computer', install: 'Install', installing: 'Installing…',
  needNode: 'Node.js is required to install it. Install it on the computer first (nodejs.org).',
  accountFor: 'Account', useDefaultAccount: "This computer's account",
  wStarting: 'Starting…', wThinking: 'Thinking…', wWorking: 'Running tools…', wWriting: 'Writing…', wReconnecting: 'Reconnecting to the computer…',
  unitSec: 's', unitMin: 'm', unitTok: 'tokens', unitTool: 'tools', unitK: 'k',
  copied: 'Copied', archived: 'Archived', revokeDevice: "Remove this device's access", defaultsTitle: 'Defaults for new chats', runningFor: 'Running · {m}m', uploadsNote: 'Sent files stay on the computer under',
  // settings
  settings: 'Settings', computers: 'COMPUTERS', addComputer: 'Add computer', hostHint: 'Tap: switch · Long-press: remove',
  removeHostChanged: 'The pairing changed while removal was in progress. Try again.',
  removeHostHint: 'Online removal revokes this browser’s pairing. Offline removal only forgets it in this panel; revoke the device on the computer to stop its key working.',
  removeHostOnline: 'Remove this computer and revoke this browser’s key? Nothing else on the computer is changed.',
  removeHostOffline: 'Forget this computer in this panel only? It is not connected, so its key will not be revoked. Revoke the device on the computer to stop the key working.',
  removeHostDirectory: 'Remove this computer from the shared directory? The gateway will ask it to revoke the gateway’s key. This browser’s key for the gateway stays unchanged.',
  removeHostRevoked: 'Computer removed. This browser’s key was revoked on it.',
  removeHostLocal: 'Computer forgotten in this panel only. Its key was not revoked; revoke the device on the computer.',
  removeHostDirectoryDone: 'Computer removed from the shared directory. The gateway requested revocation of its key on that computer.',
  removeHostFailed: 'Removal was not confirmed. The pairing is still saved; try again.',
  removingHost: 'Removing…',
  removeHost: 'Remove computer', removeHostBody: 'Online removal revokes the key for {name}. Offline removal only forgets it in this panel.',
  defaults: 'DEFAULTS', toolRow: 'Tool', modelRow: 'Model', effortRow: 'Effort', permRow: 'Permission mode', folderRow: 'Folder', firstProject: 'first project',
  defaultsHint: 'The last chat settings you change become the defaults. Pen: instant chat with them; long-press: pick first.',
  security: 'SECURITY', faceIdLaunch: 'Face ID on launch', faceIdLaunchHint: 'Locks again after 1 min in background',
  faceIdBypass: 'Face ID for bypass', faceIdBypassHint: 'Asks to authenticate when switching to bypass', authToDisable: 'Authenticate to turn this off',
  notifications: 'NOTIFICATIONS', pushApproval: 'When approval is pending', pushDone: 'When a task finishes', pushDoneHint: 'Only while the app is closed',
  pushOk: 'This device can receive notifications.',
  pushNo: "This device can't receive notifications (simulator or permission denied). A dev build on a real phone is needed.",
  host: 'HOST', system: 'System', daemon: 'Daemon', uptime: 'Uptime', activeSessions: 'Active sessions', roots: 'Roots',
  // lock
  locked: 'Locked', unlockBtn: 'Unlock with Face ID', unlockReason: 'Unlock Divan',
  // ws
  // errors from the computer, keyed by the daemon's error code
  errUnknownModel: 'That model is not in this tool’s catalog.',
  errUnknownEffort: 'That model does not support this effort level.',
  errUnsupportedLimits: 'This tool cannot enforce turn or budget limits.',
  errInvalidLimit: 'Limits must be positive finite numbers; turns must be an integer.',
  errUnknownTool: 'Unknown tool', errUnknownProvider: 'Unknown tool', errUnknownPermMode: 'Unknown permission mode',
  errInstallRunning: 'An installation is already running', errNpmMissing: 'Node.js (npm) is not installed on the computer',
  errInstallTimeout: 'The installation timed out', errInstallFailed: 'The installation failed',
  errInstallNoCli: 'Installed, but the command was not found on the computer',
  errCleanupFailed: 'The stored sign-in could not be removed. Retry source cleanup.',
  errAccountGone: 'That account was removed', errAccountProvider: 'That account belongs to a different tool',
  errDefaultAccount: "This computer's own account cannot be removed", errCliMissing: 'That CLI is not installed on the computer',
  errTooManyLogins: 'Too many sign-ins are already in progress', errNoPendingLogin: 'No sign-in is waiting for a code',
  errNoLoginSession: 'The sign-in is no longer running. Start it again.', errNoCodeNeeded: 'This tool does not ask for a code',
  errLoginTimeout: 'The sign-in timed out. Start it again.', errLoginIncomplete: 'The sign-in did not complete',
  errWrongAccount: 'That signed in as a different account than the one asked for. Start again and pick the right one.',
  errCwdOutside: 'That folder is outside the allowed roots', errNoChat: 'That chat no longer exists',
  errNoSuchFolder: 'That folder is not on this computer any more',
  errDeliveryFailed: 'This message could not start. Send it again to retry.',
  errBusy: 'Too many messages waiting in this chat', errEmptyMessage: 'Empty message', errNoPendingApproval: 'That request is no longer waiting, so nothing was run. Ask the agent to try again.',
  errApprovalExpired: 'That request timed out before your answer arrived, so it was not run. Ask the agent to try again.',
  errApprovalDropped: 'That request was dropped when the daemon restarted, so it was not run. Ask the agent to try again.',
  errApprovalAnswered: 'That request was already answered.',
  errTerminalDisabled: 'The terminal is turned off on this computer. Set terminal = true in its config.toml to use it.',
  wsNotConnected: 'not connected to the computer', wsDropped: 'connection lost', wsTimeout: 'timed out',
  errStaleFrame: 'That frame has expired. Wait for a fresh frame.',
  couldNotSendRetry: 'Could not send. Please try again.',
  errBadTicket: 'That ticket is not in the queue any more',
  errRestarting: 'The computer is restarting. Your message was not sent — try again in a moment.',
  errNoSupervisor: 'Nothing would start this daemon again, so it will not stop itself',
  errNotRestarting: 'This computer is not restarting',
  // the language setting (Settings)
  language: 'Language', langSystem: 'System', langEn: 'English',
  // audit: language-data — each language is named in its own words in the language picker
  langTr: 'Türkçe',
  // audit: end-language-data
  langNote: 'System follows this browser. Words other than English come from the computer\'s language pack.',
  langNoPack: 'No computer has given this browser a Turkish pack yet, so the panel stays in English.',
  // errors whose daemon text names the specific thing: English keeps the
  // daemon's own words, another language reads these (see ERR_GENERAL)
  errAgentExists: 'An agent with that name is already here.',
  errAgentFetchFailed: 'That agent could not be downloaded.',
  errAgentNotYours: 'That agent was not made here, so it is not changed here.',
  errAgentTooBig: 'That file is too large to be an agent.',
  errApprovalCancelled: 'The agent stopped waiting for this answer.',
  errBackgroundChat: "A routine's run does not make or change routines.",
  errBadAgent: 'That is not a valid agent.',
  errBadCard: 'That card is not valid.',
  errBadCredentials: 'The stored sign-in could not be read.',
  errBadData: 'That data is not valid.',
  errBadExecutor: 'That executor setting is not valid.',
  errBadHours: 'That number of hours is not valid.',
  errBadMailReply: 'Paste the code or the link from the e-mail.',
  errBadMilestone: 'That milestone is not valid.',
  errBadMove: 'That move is not possible.',
  errBadName: 'A name is 1 to 60 printable characters.',
  errBadOpenItem: 'That open item is not valid.',
  errBadPriority: 'A priority is a number.',
  errBadProactivity: 'That proactivity level is not valid.',
  errBadProject: 'That project is not valid.',
  errBadRequest: 'The computer could not read that request.',
  errBadSize: 'That terminal size is not valid.',
  errCancelled: 'Cancelled.',
  errCharacterTaken: 'Another agent already looks like that.',
  errControlDisabled: 'Remote control is turned off on this computer.',
  errControlUnavailable: 'Remote control is not available on this computer.',
  errCredentialsLocked: 'The tool is using that file. Close it and try again.',
  errForbidden: 'That is not allowed from this device.',
  errInvalidApprovalResponse: 'That answer does not fit the question.',
  errNoAccount: 'Choose an account for this agent.',
  errNoAgent: 'That agent is not on this computer.',
  errNoCredentials: 'That account is not signed in on this computer.',
  errNoPeer: 'There is no such computer.',
  errNoPerson: 'Nobody by that name shares this computer.',
  errNoProject: 'There is no such project.',
  errNoResident: 'There is no such agent.',
  errNoSuchCard: 'There is no such card.',
  errNoSuchProject: 'There is no such project.',
  errNoTerm: 'That terminal has ended.',
  errPeerIsSelf: 'That link is for this computer.',
  errScreenFailed: 'The screen could not be reached.',
  errTermBusy: 'The terminal is not reading its input.',
  errTermUnsupported: 'A terminal is not available on this computer.',
  errTooLarge: 'That is too large.',
  errTooManyTerms: 'Too many terminals are open.',
  errUnsupported: 'That is not supported on this computer yet.',
  errWrongProvider: 'That sign-in belongs to a different tool.',
};
export type Key = keyof typeof en;

/** The languages the panel can be shown in, and the setting that picks one.
 *
 *  English is this file. Another language is the computer's language pack
 *  `<lang>/web/i18n.json` (`{"strings": {key: text}}`, delivered by `lang.get`
 *  and kept in this browser by lang.ts), never this repository: it is English
 *  only. A key the pack does not carry, or carries empty, falls back to English
 *  one key at a time.
 *
 *  The setting is kept in this browser (`rac.lang`); `system` follows the
 *  browser's own language (`navigator.language`). */
export type Lang = 'en' | 'tr';
export type LangPref = 'system' | Lang;
export const LANG_PREFS: LangPref[] = ['system', 'en', 'tr'];
export const LANG_LABEL: Record<LangPref, Key> = { system: 'langSystem', en: 'langEn', tr: 'langTr' };
const LANG_KEY = 'rac.lang';
const PACK = 'web/i18n';

let pref: LangPref = readPref();
let browser: string = typeof navigator !== 'undefined' && navigator.language ? navigator.language : 'en';
let langVersion = 0;
const langListeners = new Set<() => void>();

function readPref(): LangPref {
  try {
    const v = typeof localStorage !== 'undefined' ? localStorage.getItem(LANG_KEY) : null;
    return isLangPref(v) ? v : 'system';
  } catch {
    return 'system';
  }
}

function langChanged(): void {
  langVersion++;
  for (const l of langListeners) l();
}

export function isLangPref(v: unknown): v is LangPref {
  return v === 'system' || v === 'en' || v === 'tr';
}

/** The language setting: System, English or Turkish. Kept in this browser. */
export function setLangPref(p: LangPref | null | undefined): void {
  const next = isLangPref(p) ? p : 'system';
  try { localStorage.setItem(LANG_KEY, next); } catch { /* private mode: this tab only */ }
  if (next === pref) return;
  pref = next;
  langChanged();
}

export function langPref(): LangPref {
  return pref;
}

/** The browser's own language (`navigator.language`), for `system`. */
export function setBrowserLocale(tag: string | null | undefined): void {
  const next = String(tag || 'en');
  if (next === browser) return;
  browser = next;
  langChanged();
}

/** The language a setting comes to in this browser. */
export function resolveLang(p: LangPref = pref, tag: string = browser): Lang {
  if (p !== 'system') return p;
  return /^tr(?:[-_]|$)/i.test(tag) ? 'tr' : 'en';
}

/** The language the panel is shown in now. */
export function activeLang(): Lang {
  return resolveLang();
}

/** The locale dates, times and numbers are written in. English keeps the
 *  panel's own `en-GB` (day before month, 24-hour clock). */
export function locale(): string {
  return activeLang() === 'tr' ? 'tr-TR' : 'en-GB';
}

/** Call `fn` whenever the setting, the browser's language or a pack changes. */
export function onLang(fn: () => void): () => void {
  langListeners.add(fn);
  const off = onPacks(fn);
  return () => { langListeners.delete(fn); off(); };
}

function langSnapshot(): number {
  return langVersion * 100003 + packsVersion();
}

/** Re-render when the language or its words change; returns the active language. */
export function useLang(): Lang {
  useSyncExternalStore(onLang, langSnapshot, langSnapshot);
  return activeLang();
}

/** The word a language pack has for `key`, or undefined. */
export function packText(lang: string, key: string): string | undefined {
  const strings = pack<{ strings?: Record<string, unknown> }>(lang, PACK)?.strings;
  const v = strings && typeof strings === 'object' ? strings[key] : undefined;
  return typeof v === 'string' && v ? v : undefined;
}

export function t(key: Key, params?: Record<string, string | number>): string {
  const lang = activeLang();
  let s = (lang !== 'en' ? packText(lang, key) : undefined) ?? en[key] ?? key;
  if (params) for (const [k, v] of Object.entries(params)) s = s.split(`{${k}}`).join(String(v));
  return s;
}

/** Every key of the English table: what a language pack has to carry. */
export function keys(): Key[] {
  return Object.keys(en) as Key[];
}

/** Daemon error code -> translation key. The daemon always sends English text
 *  next to the code, which is what we fall back to for a code we don't know. */
const ERR_KEYS: Record<string, Key> = {
  delivery_failed: 'errDeliveryFailed',
  stale_frame: 'errStaleFrame',
  unknown_model: 'errUnknownModel', unknown_effort: 'errUnknownEffort',
  unsupported_limits: 'errUnsupportedLimits', invalid_limit: 'errInvalidLimit',
  unknown_tool: 'errUnknownTool', unknown_provider: 'errUnknownProvider', unknown_perm_mode: 'errUnknownPermMode',
  install_running: 'errInstallRunning', npm_missing: 'errNpmMissing', install_timeout: 'errInstallTimeout',
  install_failed: 'errInstallFailed', install_no_cli: 'errInstallNoCli',
  cleanup_failed: 'errCleanupFailed',
  account_gone: 'errAccountGone', account_provider: 'errAccountProvider', default_account: 'errDefaultAccount',
  cli_missing: 'errCliMissing', too_many_logins: 'errTooManyLogins', no_pending_login: 'errNoPendingLogin',
  no_login_session: 'errNoLoginSession', no_code_needed: 'errNoCodeNeeded',
  login_timeout: 'errLoginTimeout', login_incomplete: 'errLoginIncomplete', bad_code: 'errBadCode',
  wrong_account: 'errWrongAccount',
  duplicate_label: 'errDuplicateLabel', empty_label: 'errEmptyLabel',
  bad_key: 'errBadKey', store_busy: 'errStoreBusy', not_an_agent: 'errNotAnAgent',
  needs_own_account: 'errNeedsOwnAccount',
  unknown_agent: 'errUnknownAgent', agent_not_removable: 'errAgentKeep', key_required: 'errKeyRequired', unknown_method: 'errUnknownMethod',
  cwd_outside: 'errCwdOutside', no_such_folder: 'errNoSuchFolder', no_chat: 'errNoChat', busy: 'errBusy',
  empty_message: 'errEmptyMessage', no_pending_approval: 'errNoPendingApproval',
  approval_expired: 'errApprovalExpired', approval_dropped: 'errApprovalDropped', approval_answered: 'errApprovalAnswered',
  terminal_disabled: 'errTerminalDisabled',
};

/** Daemon error codes whose English text is already the best thing to show
 *  (it names the agent, the number, the platform): in English it is shown as
 *  sent, as before; in another language this general sentence is read from the
 *  pack, and the daemon's English only where the pack has none. */
const ERR_GENERAL: Record<string, Key> = {
  restarting: 'errRestarting', no_supervisor: 'errNoSupervisor', not_restarting: 'errNotRestarting',
  bad_ticket: 'errBadTicket',
  agent_exists: 'errAgentExists',
  agent_fetch_failed: 'errAgentFetchFailed',
  agent_not_yours: 'errAgentNotYours',
  agent_too_big: 'errAgentTooBig',
  approval_cancelled: 'errApprovalCancelled',
  background_chat: 'errBackgroundChat',
  bad_agent: 'errBadAgent',
  bad_card: 'errBadCard',
  bad_credentials: 'errBadCredentials',
  bad_data: 'errBadData',
  bad_executor: 'errBadExecutor',
  bad_hours: 'errBadHours',
  bad_mail_reply: 'errBadMailReply',
  bad_milestone: 'errBadMilestone',
  bad_move: 'errBadMove',
  bad_name: 'errBadName',
  bad_open_item: 'errBadOpenItem',
  bad_priority: 'errBadPriority',
  bad_proactivity: 'errBadProactivity',
  bad_project: 'errBadProject',
  bad_request: 'errBadRequest',
  bad_size: 'errBadSize',
  cancelled: 'errCancelled',
  character_taken: 'errCharacterTaken',
  control_disabled: 'errControlDisabled',
  control_unavailable: 'errControlUnavailable',
  credentials_locked: 'errCredentialsLocked',
  forbidden: 'errForbidden',
  invalid_approval_response: 'errInvalidApprovalResponse',
  no_account: 'errNoAccount',
  no_agent: 'errNoAgent',
  no_credentials: 'errNoCredentials',
  no_peer: 'errNoPeer',
  no_person: 'errNoPerson',
  no_project: 'errNoProject',
  no_resident: 'errNoResident',
  no_such_card: 'errNoSuchCard',
  no_such_project: 'errNoSuchProject',
  no_term: 'errNoTerm',
  peer_is_self: 'errPeerIsSelf',
  screen_failed: 'errScreenFailed',
  term_busy: 'errTermBusy',
  term_unsupported: 'errTermUnsupported',
  too_large: 'errTooLarge',
  too_many_terms: 'errTooManyTerms',
  unsupported: 'errUnsupported',
  wrong_provider: 'errWrongProvider',
};

export function errText(code?: string | null, fallback?: string | null): string {
  const key = code ? ERR_KEYS[code] : undefined;
  if (key) return t(key);
  const general = code ? ERR_GENERAL[code] : undefined;
  const lang = activeLang();
  if (general && lang !== 'en' && packText(lang, general)) return t(general);
  return fallback || t('error');
}

/** What an answer that did not go through says. A request the daemon no longer
 *  holds says why — timed out, dropped by a restart — since trying again cannot
 *  help; only a send that never arrived is worth another press. */
export function sendError(e: any): string {
  return e?.code && e.code !== 'offline' ? errText(e.code, e.message) : t('couldNotSendRetry');
}

