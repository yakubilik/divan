// Tiny i18n. One table, English. It exists so that every user-facing string has
// a name and lives in one file — which is what makes adding a second language a
// table rather than a search through the screens.

const en = {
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
  photos: 'Photos', camera: 'Camera', video: 'Video', file: 'File', voiceMessage: 'Voice message', noTranscript: 'No transcript (transcription is off on the computer)', noSpeech: 'No speech detected', recording: 'Recording…', micDenied: 'Microphone access was not granted.', transcribing: 'Transcribing…',
  chatMenu: 'Chat', chatSettingsItem: 'Chat settings', moreSettings: 'Folder, group, limits…', modelSheetTitle: 'Model & mode', appliesNow: 'Applies immediately. Model and mode changes keep the session; each tool keeps its own session.',
  loginDone: 'Done',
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
  removeHost: 'Remove computer', removeHostBody: 'The token for {name} is deleted from this phone and revoked on the computer.',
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
  errUnknownTool: 'Unknown tool', errUnknownProvider: 'Unknown tool', errUnknownPermMode: 'Unknown permission mode',
  errInstallRunning: 'An installation is already running', errNpmMissing: 'Node.js (npm) is not installed on the computer',
  errInstallTimeout: 'The installation timed out', errInstallFailed: 'The installation failed',
  errInstallNoCli: 'Installed, but the command was not found on the computer',
  errAccountGone: 'That account was removed', errAccountProvider: 'That account belongs to a different tool',
  errDefaultAccount: "This computer's own account cannot be removed", errCliMissing: 'That CLI is not installed on the computer',
  errTooManyLogins: 'Too many sign-ins are already in progress', errNoPendingLogin: 'No sign-in is waiting for a code',
  errNoLoginSession: 'The sign-in is no longer running. Start it again.', errNoCodeNeeded: 'This tool does not ask for a code',
  errLoginTimeout: 'The sign-in timed out. Start it again.', errLoginIncomplete: 'The sign-in did not complete',
  errWrongAccount: 'That signed in as a different account than the one asked for. Start again and pick the right one.',
  errCwdOutside: 'That folder is outside the allowed roots', errNoChat: 'That chat no longer exists',
  errNoSuchFolder: 'That folder is not on this computer any more',
  errBusy: 'Too many messages waiting in this chat', errEmptyMessage: 'Empty message', errNoPendingApproval: 'That request is no longer waiting, so nothing was run. Ask the agent to try again.',
  errApprovalExpired: 'That request timed out before your answer arrived, so it was not run. Ask the agent to try again.',
  errApprovalDropped: 'That request was dropped when the daemon restarted, so it was not run. Ask the agent to try again.',
  errApprovalAnswered: 'That request was already answered.',
  errTerminalDisabled: 'The terminal is turned off on this computer. Set terminal = true in its config.toml to use it.',
  wsNotConnected: 'not connected to the computer', wsDropped: 'connection lost', wsTimeout: 'timed out',
};
export type Key = keyof typeof en;

export function t(key: Key, params?: Record<string, string | number>): string {
  let s = en[key] ?? key;
  if (params) for (const [k, v] of Object.entries(params)) s = s.split(`{${k}}`).join(String(v));
  return s;
}

/** Daemon error code -> translation key. The daemon always sends English text
 *  next to the code, which is what we fall back to for a code we don't know. */
const ERR_KEYS: Record<string, Key> = {
  unknown_tool: 'errUnknownTool', unknown_provider: 'errUnknownProvider', unknown_perm_mode: 'errUnknownPermMode',
  install_running: 'errInstallRunning', npm_missing: 'errNpmMissing', install_timeout: 'errInstallTimeout',
  install_failed: 'errInstallFailed', install_no_cli: 'errInstallNoCli',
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

export function errText(code?: string | null, fallback?: string | null): string {
  const key = code ? ERR_KEYS[code] : undefined;
  return key ? t(key) : (fallback || t('error'));
}

/** What an answer that did not go through says. A request the daemon no longer
 *  holds says why — timed out, dropped by a restart — since trying again cannot
 *  help; only a send that never arrived is worth another press. */
export function sendError(e: any): string {
  return e?.code && e.code !== 'offline' ? errText(e.code, e.message) : 'Could not send. Please try again.';
}

export const LOCALE = 'en-US';
