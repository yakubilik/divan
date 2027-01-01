// Tiny i18n. Every string the app shows is in here, in English. One name per
// string, in one file, is what keeps adding a language a table rather than a
// search through the screens: another language is a pack of the same names
// (see `t` below).
import { onPacks, pack, packsVersion } from './lang';

const en = {
  // common
  cancel: 'Cancel', save: 'Save', delete: 'Delete', remove: 'Remove', error: 'Something went wrong', none: 'None',
  // welcome (the two steps before pairing)
  welStep1: 'Step 1 of 2', welStep2: 'Step 2 of 2',
  welTitle1: 'Install the daemon on your computer',
  welBody1: 'It runs next to Claude Code, Codex and Gemini (Antigravity) and relays your chats to this phone. Run this in a terminal:',
  welCopy: 'Tap to copy', welCopied: 'Copied',
  welWindows: 'On Windows, run daemon\\install.ps1 in PowerShell instead.',
  welTitle2: 'Put both devices on one private network',
  welBody2: 'Your phone reaches the computer over a tailnet. Nothing is opened to the internet.',
  welTailscale: 'Download Tailscale',
  welNext: 'Next', welStart: 'Pair computer', welSkip: 'Already done?',
  // pair
  pairTitle: 'Pair computer', pairAddTitle: 'Add computer',
  pairSubtitle: 'Run this on your computer:',
  pairConnect: 'Connect', pairManualBtn: 'Enter IP and token',
  pairBadCode: 'Unrecognized code', pairBadCodeBody: 'This is not a divan pairing code.',
  pairLinkAsk: 'Pair with {name}?',
  pairLinkAskBody: 'Only if you asked for this link on your own computer just now.',
  pairLinkUnreachable: "Can't reach the computer",
  pairLinkUnreachableBody: 'It did not answer, or it is not the computer this code is for. Check that it is on, then run the command again for a new code.',
  pairLinkRefused: 'Code not accepted',
  pairLinkRefusedBody: 'A pairing code works once, for ten minutes. Run the command again for a new one.',
  pairLinkUnavailable: 'This build cannot use this code',
  pairLinkUnavailableBody: 'Pairing without a tailnet needs a newer build of the app.',
  // chats
  chats: 'Chats', search: 'Search', archive: 'Archive', ungrouped: 'Daily', computer: 'Computer',
  active: '{n} active', connecting: 'connecting', unauthorized: 'no access', offline: 'offline',
  noChats: 'No chats yet', cantConnect: "Can't reach {host}", noAccess: 'Access denied', noAccessHint: "This phone's token was revoked on {host}. Pair again to reconnect.",
  hintNew: 'Tap the pen for a new chat. Long-press it to choose the folder and model.',
  hintOffline: 'Make sure the computer is awake and connected to your tailnet.',
  running: 'Running…', emptyChat: 'Empty chat', awaiting: 'Needs approval',
  bgOne: 'In the background · {what}', bgAgent: 'A helper is still working', bgTask: 'A task is still running', bgMany: '{n} tasks in the background',
  lightUnread: 'Finished, not seen yet', lightFailed: 'Ended in an error, not seen yet', now: 'now', yesterday: 'yesterday',
  pin: 'Pin', unpin: 'Unpin', rename: 'Rename', chatName: 'Chat name', moveToGroup: 'Move to group', moveToGroupMore: 'Move to group…', giveTo: 'Give to {name}',
  archiveAction: 'Archive', unarchive: 'Unarchive', deleteChat: 'Delete chat', deleteChatBody: 'History is deleted from the computer too.',
  noGroup: 'Daily', newGroupTitle: 'New group', groupName: 'Group name',
  viewGrouped: 'Grouped', viewFlat: 'Flat',
  groupedShort: 'Grouped', flatShort: 'Flat', newGroupAction: 'New group…',
  deleteGroup: 'Delete group', deleteGroupBody: 'Chats are kept; they only leave the group.', couldNotOpen: "Couldn't open",
  // resident agents: the roster over the chat list, a home chat, an agent's page
  agAgents: 'Agents', agWaitingCount: '{n} waiting for you', agAbout: 'About {name}',
  agPaused: 'Paused', agNeedsYou: 'Needs you', agThinking: 'Thinking', agWorking: 'Working',
  agFailed: 'Something did not run', agNews: 'Has news for you', agResting: 'Quiet hours', agIdle: 'Free',
  agWorkingOn: 'Working: {what}', agNeedsYouOn: 'Needs you: {what}', agFailedOn: 'Something did not run: {what}', agNewLine: 'New: {what}',
  agOnItsOwn: '{title} · on its own', agOnItsOwnBare: 'On its own', agDidNotRun: '{title} · did not run', agDidNotRunBare: 'Did not run',
  agLastReport: 'last report {when}', agToday: 'today {time}',
  agOpenHome: 'Open home chat', agLastSaid: 'Last said: {what}', agHomeEmpty: 'Nothing said yet',
  agRoutines: 'Routines', agAskToAdd: 'Ask {name} in its chat to add one',
  agSettling: '{name} is deciding what to keep an eye on.',
  agNoRoutines: 'None yet. Ask {name} in its chat, for example: “every morning at 8, tell me what changed in my projects”.',
  agEveryMinute: 'Every minute', agEveryMinutes: 'Every {n} minutes', agEveryHour: 'Every hour', agEveryHours: 'Every {n} hours',
  agEveryDay: 'Every day', agEveryDays: 'Every {n} days', agDailyAt: 'Every day at {time}', agWeekdaysAt: 'Weekdays at {time}',
  agWeekendsAt: 'Weekends at {time}', agOnceAt: 'Once, {day} at {time}', agDaysAt: '{days} at {time}',
  agRunningNow: 'running now', agRoutinePaused: 'paused', agNext: 'next {when}', agNextAfterQuiet: 'next {when}, after quiet hours',
  agHeldQuiet: 'held by quiet hours', agHeldOff: 'held: speaks up only when asked', agHeldPaused: 'held: {name} is paused',
  agCheckKind: 'only if it matters', agTaskKind: 'reports every time', agOwnIdea: 'its own idea',
  agFailure: '1 failure in a row', agFailures: '{n} failures in a row',
  agRunNow: 'Run now', agPauseRoutine: 'Pause', agResumeRoutine: 'Resume', agRemoveRoutine: 'Remove routine',
  agRemoveRoutineBody: 'Its past runs stay on record.', agRoutineMenu: 'Routine: {title}',
  agRecentRuns: 'Recent runs', agRunQuiet: 'nothing to say', agRunReported: 'reported', agRunFailed: 'failed',
  agRunRunning: 'running', agRunSkipped: 'skipped',
  agSpeaksUp: 'Speaks up',
  agSpeaksOff: 'Only when asked', agSpeaksOffNote: 'Its own checks do not run. What you scheduled still does.',
  agSpeaksLow: 'Rarely', agSpeaksLowNote: 'Comes to you only for what needs you today.',
  agSpeaksNormal: 'Sometimes', agSpeaksNormalNote: 'Comes to you with what is new and matters.',
  agSpeaksHigh: 'Often', agSpeaksHighNote: 'Also tells you what is worth knowing.',
  agQuietHours: 'Quiet hours', agQuietNote: 'No check-ins in these hours. What you scheduled still runs.',
  agQuietAsk: 'From when to when, as 22:00-08:00.', agQuietBad: 'Write it as 22:00-08:00.',
  agPause: 'Pause {name}', agResume: 'Resume {name}', agPausedNote: '{name} is paused: none of its routines run.',
  agRemoveTitle: 'Remove {name}?', agRemoveBody: 'Its routines go with it. Its chat stays, as an ordinary chat.',
  agGone: 'This agent is not on this computer any more.',
  // new chat / settings sheet
  newChat: 'New chat', tool: 'Tool', model: 'Model', effort: 'Effort', permMode: 'Permission mode', folder: 'Folder', group: 'Group',
  startChat: 'Start chat', couldNotStart: "Couldn't start", noFolders: 'No folders under the allowed roots.',
  ncAgent: 'Agent', ncNoAgent: 'No agent', ncNoAgentHint: "A plain chat, with this computer's usual instructions",
  agentAboutHermes: 'One agent with many abilities: it reads the right skill for the job instead of improvising.',
  agentAboutCreator: 'Asks what you want, then writes an agent for you.',
  ncReadingAgents: 'Reading agents…', ncChatWith: 'Chat with {name}', ncProjectAgent: 'project',
  ncSearchFolders: 'Search folders…', ncRecent: 'Recent', ncAdvanced: 'Advanced', ncChooseSettings: 'Choose settings', ncCapsPerChat: 'caps apply to each request',
  ncUnlimited: 'unlimited', ncBypassWarn: 'bypass skips the permission questions. The dangerous-command list still asks, even here.',
  ncNoModels: 'Could not fetch the model list — the computer may be offline',
  bypassAuth: 'Authenticate for bypass mode',
  chatSettings: 'Chat settings', titleLabel: 'Title', limits: 'Limits', maxTurns: 'Max turns', maxBudget: 'Max budget',
  budgetClaudeOnly: 'Budget applies to Claude only.', sessionInfo: 'session {id} · total ${cost}',
  idsSection: 'Identifiers', chatId: 'Chat id', sessionId: 'Session id',
  totalCost: 'total ${cost}',
  notYet: 'not yet', couldNotSave: "Couldn't save",
  // chat
  message: 'Message', noConnection: 'No connection',
  notSent: "Couldn't send", noPermission: 'No permission', photosDenied: 'Photo access was not granted.', uploadFailed: 'Upload failed',
  lookAtFile: 'Look at the attached file.', allow: 'Allow', deny: 'Deny', allowSession: 'Always allow {tool} this session',
  pending: 'PENDING', danger: 'DANGEROUS', moneyTitle: 'Heads up! This agent will **spend money**!', allowed: 'Allowed', allowedSession: 'Allowed for this session', denied: 'Denied', expired: 'Expired',
  approvalExpired: 'Permission timed out, so it was not run', approvalDropped: 'Dropped when the daemon restarted, so it was not run',
  errorPrefix: 'Error: ', empty: '(empty)', stopped: 'stopped',
  dropHere: 'Drop to attach',
  voiceTranscribing: 'Sent · Transcribing…',
  fileOpenFailed: 'The file could not be opened',
  photos: 'Photos', camera: 'Camera', video: 'Video', file: 'File', secret: 'Secret', voiceMessage: 'Voice message', noTranscript: 'No transcript (transcription is off on the computer)', noSpeech: 'No speech detected', micDenied: 'Microphone access was not granted.',
  secretSlash: '/secret', secretSlashAliases: '/secret,/password', secretSlashHint: 'Send a masked password or key',
  secretTitle: 'Send a secret', secretLabel: 'Label (optional)', secretLabelPlaceholder: 'e.g. GitHub token, Instagram password',
  secretValue: 'Secret', secretValuePlaceholder: 'Type or paste the password or key',
  secretBoxHint: 'Saved directly to this computer\u2019s keychain. Never written to drafts or chat history.',
  secretShow: 'Show secret', secretHide: 'Hide secret', secretBoxFailed: 'Could not save the secret',
  secretOffline: 'Connect to the computer first to send a secret.',
  chatMenu: 'Chat', chatSettingsItem: 'Chat settings', moreSettings: 'More settings',
  accounts: 'Accounts',
  addAccount: 'Add {p} account', notSignedIn: 'Not signed in', signIn: 'Sign in', signOut: 'Sign out',
  errBadCode: 'That is not the authorization code. Open the sign-in page again.',
  errStoreBusy: 'GitHub is rate-limiting that computer. Try again in a while.',
  errNeedsOwnAccount: 'This needs an account you added. On the computer\u2019s own account its skills would be written into your own settings.',
  errNotAnAgent: 'That file is not an agent definition.', errUnknownAgent: 'That agent is not in the list.',
  errAgentKeep: 'That agent was not installed by this app, so it stays.',
  errKeyRequired: 'Paste the key first.', errUnknownMethod: 'That sign-in method is not available.',
  errDuplicateLabel: 'An account with that name already exists.',
  errEmptyLabel: 'Give the account a name.',
  accountOptions: 'Account', makeDefault: 'Make default', renameAccount: 'Rename',
  renameAccountTitle: 'New name', signOutBody: 'The computer signs out of this account. You can sign in again later.',
  signOutAccount: 'Sign out of this account?', deleteAccount: 'Delete account', loginBusy: 'A sign-in is already in progress. Finish it first.',
  tapToCopy: 'Tap to copy',
  creatingAccount: 'Adding\u2026',
  otherWay: 'Use another way', continueBtn: 'Continue',
  mToken: 'Claude token (1 year)', mTokenBody: 'Sign in once on a page; the sign-in lasts a year instead of 30 days.',
  mSubscription: 'Subscription', mSubscriptionBody: 'Pro, Max or Team plan. Opens the sign-in page here.',
  mConsole: 'Console', mConsoleBody: 'Usage-billed organization account.',
  mSso: 'SSO', mSsoBody: "Your company's identity provider.",
  mApiKey: 'API key', mApiKeyBody: "Paste a key; it's stored on the computer.",
  mDevice: 'Device code', mDeviceBody: 'Enter a short code on any browser.',
  mGoogle: 'Google account', mGoogleBody: 'Opens Google in Safari; paste the code its last page shows.',
  mBrowserHere: 'Browser on that computer', mBrowserHereBody: 'Finishes by itself, if you are sitting at that computer.',
  keyTitle: 'Paste your API key',
  keyCheckingTitle: 'Checking the key', keyChecking: 'Trying the key on the computer…',
  keyPlaceholder: 'Paste the key',
  errBadKey: 'That key did not work.',
  errNeedsToken: 'Only a token sign-in can be shared. Sign this account in with a Claude token first.',
  limFiveHour: '5-hour', limWeekAll: 'Weekly', limWeekOpus: 'Weekly · Opus',
  limWeekSonnet: 'Weekly · Sonnet', limOverage: 'Extra usage',
  limResetsNow: 'Resetting now', limResetsIn: 'Resets in {h}h {m}m',
  limNone: 'No reading yet — send a message and the plan reports itself.',
  software: 'Software', upToDate: 'up to date',
  behindN: '{n} commits behind', updateNow: 'Update now', updating: 'Updating…',
  updNoRepo: 'not installed from git', updClean: 'already up to date',
  updDirty: 'uncommitted changes', updAhead: 'unpushed commits',
  updBusy: 'a turn is running', updFailed: 'Update failed: {e}',
  creatorLabel: 'Agent creator', creatorDesc: 'Asks what you want, then writes an agent for you.',
  addAgent: 'Add agent',
  hStep1: 'Skills downloaded',
  hStep2: 'Agent definition written',
  hStep3: 'Ready',
  installNamed: 'Install {name}', nSkills: '{n} skills', goToAgents: 'Done', goToAccounts: 'Add an account',
  hermesNeedsAccount: 'Hermes keeps its skills in the account you install it under. Add a Claude account first — on the computer’s own account they would land in your own settings.',
  installInto: 'Install to account',
  hermesPickAccount: 'Pick the account to install into. On the computer’s own account Hermes’s skills would land in your own settings, so it will not install there.',
  removeAgent: 'Remove agent', removeAgentBody: 'The definition is deleted from the computer.',
  chatsTab: 'Chats', agentsTab: 'Agents',
  loginCodeCaught: 'Code received', loginFinishing: 'Finishing the sign-in on the computer…',
  loginStrayed: 'You may be signed in with a different account. Start over with a clean sign-in form.',
  loginReturn: 'Start over',
  moveSignIn: 'Move a sign-in from another computer', moveFromAnother: 'Move from another computer',
  moveSource: 'Sources', moveButton: 'Move to this computer',
  moveWarn: "This moves the sign-in. It's removed from the source only after it's verified here.",
  moveNoHosts: 'No other computer is paired yet. Add one under Computers first.',
  moveNoAccounts: 'No signed-in account', moveLoadingHost: 'Reading accounts…',
  moveWorking: 'Moving…',
  moveDone: 'Signed in', moveDoneBody: '{label} now uses this account. Sign in again on {host} when you need it there.',
  moveCleanupUnreadable: 'The saved transfer could not be read. Retry, or review the source sign-in before clearing this reminder. No sign-in has been removed.',
  moveCleanupReview: 'Review cleanup manually',
  moveCleanupReviewBody: 'Review the source computer before continuing. Keep any newer sign-in; remove only the old transferred sign-in if needed. Clearing this reminder does not sign out either computer and does not confirm that source cleanup succeeded.',
  moveCleanupReviewed: 'I reviewed it; clear the reminder',
  moveCleanupPending: 'Signed in; source cleanup pending',
  moveCleanupBody: 'The sign-in was verified here. Removal of the stored sign-in on {host} is not confirmed. Retry cleanup without importing again.',
  moveRetryCleanup: 'Retry source cleanup',
  moveSourceUnavailable: 'Pair the source computer again to finish cleanup.',
  moveCleanupUpgrade: 'Update the source daemon and phone app before moving this sign-in. Safe source cleanup is not supported. Keep any current source login; review an older transfer on that computer manually.',
  moveCleanupLegacy: 'This saved transfer has no safety proof. Keep the current source login and review the old transfer on that computer manually. Do not sign out a newly signed-in account. Update the app and daemon before moving again.',
  moveFailed: 'The sign-in did not work here', moveKeptSource: 'Nothing was changed on {host}.',
  moveConfirm: 'Move this sign-in?', moveConfirmBody: '{host} will be signed out of {label}.',
  copyUnauthorized: 'That computer refused this phone. Pair it again under Computers.',
  removeAccount: 'Remove account', removeAccountBody: 'The login is revoked on the computer and chats using it are released.',
  accountName: 'Account name', accountNameHint: 'e.g. Work, Second subscription',
  ranTools: 'Ran {n} tools',
  loginOpenAgain: 'Open the sign-in page',
  loginCodeLabel: 'The long code the page shows at the end',
  wrongCodeTitle: 'That looks like the e-mailed code',
  wrongCodeBody: 'Those 6 digits go on the sign-in page you started on, not here. Type them there, approve, and the page gives you a long code — that is the one for this field.',
  sendAnyway: 'Send anyway',
  loginSubmit: 'Send',
  loginEmail: 'you@example.com', loginContinue: 'Continue',
  loginWaiting: 'Waiting for sign-in…', loginOk: 'Signed in', loginFailed: 'Sign-in failed', tryAgain: 'Try again',
  cliMissing: '{p} CLI not found', install: 'Install', installing: 'Installing…',
  needNode: 'Node.js is required to install it. Install it on the computer first (nodejs.org).',
  needBrew: 'Homebrew is required to install it. Install it on the computer first (brew.sh).',
  accountFor: 'Account', useDefaultAccount: "Computer's own account",
  acctSwitch: 'Account', acctSwitchGo: 'Switch',
  acctSwitchBody: 'Run this chat on {name}? The thread starts fresh there — each account keeps its own transcripts, so this conversation will not be remembered.',
  acctSwitchBusy: 'Wait for the turn to finish, or stop it first.',
  wStarting: 'Starting…', wReconnecting: 'Reconnecting…',
  unitSec: 's', unitMin: 'm', unitHour: 'h', unitDay: 'd', unitTok: 'tok', unitTool: 'tools', unitK: 'k',
  copied: 'Copied', secretCopied: 'Copied · cleared in 1 min', secretExpired: 'expired', secretFailed: "Couldn't copy", secretHint: 'Copies the key without showing it', archived: 'Archived', revokeDevice: "Revoke this device's access", runningFor: 'Working for {m} min',
  // the account pool
  pool: 'Pool', poolSection: 'Pool', on: 'On', off: 'Off',
  poolOn: 'Pool on',
  poolHint: 'When an account reaches a threshold, its chats move to the next account in order.',
  poolNeedsTwo: '{p} needs at least two accounts to pool.',
  poolOrderHint: 'The order is the policy: chats start on #1 and move down as accounts fill up.',
  poolThreshold5h: '5-hour threshold', poolThresholdWeek: 'Weekly threshold',
  poolOverage: 'Overage', poolOverageAccount: 'Follow account setting',
  poolOverageNever: 'Never',
  poolReserve: 'Reserve',
  poolReserveHint: 'Kept free on each account when overage is off.',
  poolStrict: 'strict', poolMargin: '{percent}% margin',
  poolSpending: 'spending extra usage now',
  poolChatPin: 'Pin this chat to its account', poolChatPinHint: "The pool won't move it when limits hit",
  poolBlocked: 'blocked until {time}', poolBlockedNoTime: 'blocked', poolOnOverage: 'in overage',
  poolUnknown: 'unknown', poolFree: '{percent}% free',
  poolExhausted: 'Every sign-in is out of plan. This turn will stop when the limit does.',
  poolExhaustedUntil: 'Every sign-in is out of plan until {time}. This turn will stop when the limit does.',
  // settings
  settings: 'Settings', computers: 'Computers', addComputer: 'Add computer', hostHint: 'Long-press a computer to remove it.',
  viewScreen: 'View its screen',
  toLatest: 'Go to the latest message',
  removePending: 'Pending messages to delete from this phone: {n}.',
  removeHost: 'Remove computer', removeHostBody: 'Revoke this phone on {name}, then remove its pairing and cached chats from this phone.',
  removeHostFailed: 'Removal did not finish',
  removeHostFailedBody: 'The pairing was kept. Retry revoking this phone on {name}, or forget it locally. Local forgetting does not revoke the token on the computer; revoke the device there when it is reachable.',
  forgetLocal: 'Forget on this phone',
  historyDeniedBody: 'This computer refused the pairing. Cached chats are no longer available for it. Pair again to download the history this computer allows. Other offline computers keep their cached chats.',
  pairLegacyAskBody: 'This legacy connection relies on your network for privacy. Use a trusted network or your encrypted VPN. Pair only with a computer you recognize. For pinned encryption, use a Link pairing code.',
  pairUnlockFirst: 'Unlock before pairing',
  pairSaveFailed: 'The pairing could not be saved. Please try again.',
  deviceAuthUnavailable: 'Unavailable: set up a device passcode or biometrics in system settings. This phone currently has no app lock.',
  lanShortcut: 'Faster at home',
  lanShortcutNote: 'Direct Wi-Fi link, no encryption',
  lanTrustTitle: 'Trust the LAN for {name}?',
  lanTrustBody: 'The local address is verified, but your token and chat content rely on the local network for privacy. Enable only on a network you trust. You can turn this off at any time.',
  lanTrustConfirm: 'Turn on',
  lanKeepAddress: 'Keep paired address',
  lanSaveFailed: 'The LAN preference could not be saved. Try again in Settings.',
  loginNotPending: 'This sign-in is no longer pending. Return to the account and start again.',
  defaults: 'Defaults', toolRow: 'Tool', modelRow: 'Model', permRow: 'Permission mode',
  permDefaultFixed: 'New chats open in {mode}, this computer\'s default. Another mode is picked per chat.',
  security: 'Security', faceIdLaunch: 'Face ID on launch',
  faceIdBypass: 'Face ID before bypass', authToDisable: 'Authenticate to turn this off',
  notifications: 'Notifications', pushApproval: 'Approval requests', pushDone: 'Turn finished',
  pushOk: 'Push token received',
  host: 'Host', system: 'OS', daemon: 'Daemon', uptime: 'Uptime', activeSessions: 'Active sessions', roots: 'Allowed roots',
  call: 'Call',
  // lock
  locked: 'Locked', unlockBtn: 'Unlock', unlockReason: 'Unlock Divan',
  // the page an out-of-date app is held at (components/update-wall)
  updateTitle: 'Update Divan',
  updateBody: 'A newer version is on the App Store. This one can no longer be used; update to carry on.',
  updateBtn: 'Open the App Store',
  // errors from the computer, keyed by the daemon's error code
  errUnknownModel: 'That model is not in this tool’s catalog.',
  errUnknownEffort: 'That model does not support this effort level.',
  errUnsupportedLimits: 'This tool cannot enforce turn or budget limits.',
  errInvalidLimit: 'Limits must be positive finite numbers; turns must be an integer.',
  errUnknownTool: 'Unknown tool', errUnknownProvider: 'Unknown tool', errUnknownPermMode: 'Unknown permission mode',
  errInstallRunning: 'An installation is already running', errNpmMissing: 'Node.js (npm) is not installed on the computer',
  errBrewMissing: 'Homebrew is not installed on the computer',
  errInstallTimeout: 'The installation timed out', errInstallFailed: 'The installation failed',
  errInstallNoCli: 'Installed, but the command was not found on the computer',
  errCleanupFailed: 'That sign-in cleanup could not complete.',
  errAccountGone: 'That account was removed', errAccountProvider: 'That account belongs to a different tool',
  errDefaultAccount: "This computer's own account cannot be removed", errCliMissing: 'That CLI is not installed on the computer',
  errTooManyLogins: 'Too many sign-ins are already in progress', errNoPendingLogin: 'No sign-in is waiting for a code',
  errNoLoginSession: 'The sign-in is no longer running. Start it again.', errNoCodeNeeded: 'This tool does not ask for a code',
  errLoginTimeout: 'The sign-in timed out. Start it again.', errLoginIncomplete: 'The sign-in did not complete',
  errWrongAccount: 'That signed in as a different account than the one asked for. Start again and pick the right one.',
  errCwdOutside: 'That folder is outside the allowed roots', errNoChat: 'That chat no longer exists',
  errNoSuchFolder: 'That folder is not on this computer any more',
  errDeliveryFailed: 'This message could not start. Send it again to retry.',
  errBusy: 'The computer is busy with that. Try again shortly.', errEmptyMessage: 'Empty message', errNoPendingApproval: 'That request is no longer waiting, so nothing was run. Ask the agent to try again.',
  errApprovalExpired: 'That request timed out before your answer arrived, so it was not run. Ask the agent to try again.',
  errApprovalDropped: 'That request was dropped when the daemon restarted, so it was not run. Ask the agent to try again.',
  errApprovalAnswered: 'That request was already answered.',
  errTerminalDisabled: 'The terminal is turned off on this computer. Set terminal = true in its config.toml to use it.',
  errBadTicket: 'That ticket is not in the queue any more',
  errRestarting: 'The computer is restarting. Your message was not sent — try again in a moment.',
  errNoSupervisor: 'Nothing would start this daemon again, so it will not stop itself',
  errNotRestarting: 'This computer is not restarting',
  // talk (the realtime call)
  talkTitle: 'Call', talkTitleChat: 'Call about this chat',
  talkConnecting: 'Connecting', talkPreparing: 'Waking the voice on the computer', talkListening: 'Listening',
  talkHearing: 'Hearing you', talkThinking: 'Thinking', talkSpeaking: 'Speaking', talkReconnecting: 'Reconnecting',
  talkEnded: 'Call ended', talkEnd: 'End call', talkClose: 'Close', talkAgain: 'Call again',
  talkMute: 'Mute', talkSpeaker: 'Speaker',
  talkYes: 'Yes, do it', talkNo: 'Cancel',
  talkPendingSend: 'Send to {title}', talkPendingStart: 'New chat in {title}', talkPendingApprove: 'Allow in {title}',
  talkPendingDeny: 'Deny in {title}', talkPendingStop: 'Stop {title}',
  talkPendingHint: 'Say yes or no, or tap.',
  talkOpenApp: 'Open it in the app',
  talkAppOnly: 'This approval cannot be answered by voice.',
  talkNumbers: 'end of speech to first sound: {median} median over {turns} answers',
  talkLost: 'The connection was lost.', talkNoMic: 'The microphone is not allowed. Allow it in Settings.',
  talkUnavailable: 'Calls are not in this build.', talkOff: 'Calls are switched off on this computer.',
  talkNotHeard: 'not taken as speech',
  // the socket, in words
  close: 'Close',
  wsNotConnected: 'not connected to the computer', wsDropped: 'connection lost', wsTimeout: 'timed out',
  // strings the redesign added, in screen order
  welNet1: 'Install Tailscale on the computer and on this phone',
  welNet2: 'Sign in to the same account on both',
  welNet3a: 'The computer gets a ',
  welNet3b: " address. You'll pair with that.",
  welSkipLink: 'Pair now',
  back: 'Back',
  pairSubtitleAdd: 'Run this on the new computer:',
  pairPoint: 'Point at the QR code in your terminal',
  pairCameraOff: 'Camera access is off',
  pairCameraOffHint: 'Enter the details from the terminal instead.',
  pairHost: 'Host',
  pairPort: 'Port',
  pairToken: 'Token',
  searchChats: 'Search titles and messages',
  pairAgain: 'Pair again',
  newGroupHint: 'Chats will switch to grouped view so the new group is visible.',
  create: 'Create',
  groupNameEmpty: 'Give the group a name.',
  renameChat: 'Rename chat',
  renameGroup: 'Rename group',
  acctForChat: 'Account for this chat',
  acctSwitchHint: "Switching accounts resets this chat's memory.",
  add: 'Add',
  agentsBelong: 'Agents belong to a Claude account.',
  agentsFor: 'Agents for ',
  agentsHas: ' has {n}.',
  appliesNowShort: 'this chat · applies now',
  authCodeLabel: 'Authorization code',
  autoOff: 'Auto-update off',
  autoOn: 'Auto-update on',
  cantUpdate: "Can't update: {why}",
  change: 'Change',
  cliInstallHint: 'npm is available on {host}. Install it globally to add {p} accounts.',
  cliInstallBrewHint: 'Installs Google\'s Antigravity CLI (agy) with Homebrew on {host}.',
  codeLabel: 'Code',
  computersTitle: 'Computers',
  deviceBody: 'Open the device page on any signed-in browser and type the code below.',
  deviceCode: 'Device code',
  deviceTitle: 'Enter this code in your browser',
  dirtyFiles: '{n} dirty files',
  dropHint: 'Uploads to {host} right away',
  emailLabel: 'Email',
  faceIdForBypass: 'Device authentication is required to choose bypass',
  hStep1Now: 'Downloading skills…',
  hStep2Now: 'Writing the agent definition…',
  hostRefresh: 'Refreshes every 30 s while open.',
  keyWarnHost: 'The key is stored on {host}, not on this phone.',
  latest: 'Latest: “{s}”',
  limMeasuredH: 'measured {h} h ago',
  limMeasuredM: 'measured {m} min ago',
  limMeasuredNow: 'measured just now',
  limPlan: 'plan',
  poolReached: '{from} reached its {window} limit',
  poolSignedOut: '{from} could not sign in',
  limResetsAt: 'Resets {when}',
  limTitle: 'Usage limits',
  loginBrowserTitle: 'Finish in the browser',
  loginMailStarting: 'Sending the sign-in email…',
  loginMailTitle: 'Check your email',
  loginMailBody: 'Claude sent a sign-in email to {email}. Paste the code from it, or the link itself.',
  loginMailLabel: 'Code or link',
  loginMailPlaceholder: '123456 or https://claude.ai/…',
  loginMailWrong: 'That did not work. Check the newest email and try again.',
  loginCaptcha: 'Claude wants a check solved first.',
  loginCaptchaSolve: 'Solve it',
  loginEmailTitle: 'Sign in with your email',
  loginFinishTitle: 'Finish signing in',
  loginVerifyTitle: 'Verify your Google account',
  loginVerifyBody: 'Google wants this account confirmed, usually with a phone number, before Gemini works with it. Open the page and finish there; this screen moves on by itself.',
  loginVerifyOpen: 'Open Google',
  loginFinishingTitle: 'Finishing the sign-in',
  loginStrayedTitle: "This isn't the sign-in page",
  modelTitle: 'Model',
  modelNoChat: 'This chat is no longer on the computer, so there is nothing to set here.',
  moveExported: 'Exported from {host}',
  moveExporting: 'Exporting from {host}…',
  moveImported: 'Imported to {host}',
  moveVerifying: 'Verifying…',
  nError: '{n} error',
  nErrors: '{n} errors',
  nTools: '{n} tools',
  nameTakenOn: '“{name}” is already used on {host}. Try another name.',
  newGroupPill: '+ New group',
  noAgentsHere: 'No agents on this account',
  outStorageError: 'Could not save or restore pending messages: {error}',
  outRecovered: 'Some saved messages were damaged. Recovered messages need review before retrying. Original data was kept on this phone.',
  outRecoveredRetry: 'Recovered from damaged storage. Check whether this message was already sent or deleted before retrying.',
  notSentBody: 'Your message and attachments are back in the composer.',
  outSending: 'Sending…', outFailed: 'Not sent · Tap to retry',
  copyCode: 'Copy code', diagramFailed: "Couldn't draw the diagram",
  // the widget cards an agent draws in a chat (src/components/widget.tsx)
  wgCopy: 'Copy', wgDraft: 'Draft', wgTo: 'To', wgCc: 'Cc', wgSubject: 'Subject',
  wgOpenMail: 'Open in Mail', wgOpenMessages: 'Open in Messages',
  wgQuiz: 'Quiz', wgFlashcards: 'Flashcards', wgNext: 'Next', wgBack: 'Back', wgSeeScore: 'See score',
  wgQuestionOf: 'Question {n} of {total}', wgCardOf: '{n} / {total}', wgTapToFlip: 'Tap to flip',
  wgScore: '{n} of {total} correct', wgAgain: 'Start over',
  wgServings: 'Servings', wgIngredients: 'Ingredients', wgSteps: 'Steps', wgStartCooking: 'Start cooking',
  wgStepOf: 'Step {n} of {total}', wgDone: 'Done',
  wgViewAll: 'View all {n} steps', wgShowLess: 'Show less',
  wgHighLow: 'H {h} · L {l}', wgFeels: 'Feels like {t}', wgPick: 'Pick', wgOther: 'Other',
  wgTimerStart: 'Start a {t} timer', wgTimerPause: 'Pause the timer, {t} left', wgTimerResume: 'Resume the timer, {t} left',
  wgTimerAgain: 'Timer done. Start it again', wgTimerDone: 'Done', wgTimerReset: 'Reset the timer', wgTimerFinishedStep: 'Step {n}: timer finished',
  wgFewer: 'Fewer servings', wgMore: 'More servings', wgExitCooking: 'Leave cooking mode',
  wgShowPictures: 'Show pictures from {host}',
  outFailedTitle: 'Message not sent', outRetry: 'Try again', outDiscard: 'Delete message',
  online: 'online',
  openDevicePage: 'Open device page',
  ownShort: "Computer's own",
  pickMethodTitle: 'How do you want to sign in?',
  poolMovedTo: 'Moved to ',
  // Hermes Agent's review after a turn wrote to its skills or memory (docs/hermes.md)
  hermesLearned: 'Hermes learned: ',
  poolOrderOf: '{p} order',
  prefillsPage: 'Pre-fills the sign-in page.',
  ranCommands: 'Ran {n} commands',
  ranSearches: 'Ran {n} searches',
  ranCommand: 'Ran 1 command', ranSearch: 'Ran 1 search', ranTool: 'Ran 1 tool',
  returning: 'Returning…',
  skillsWhere: "Skills are written to the account's folder.",
  toolInput: 'Input',
  toolOutput: 'Output',
  // An empty chat opens on one of these, picked at random; `{name}` is
  // ", <name>" or nothing.
  hello1: "What's up{name}?", hello2: 'What are we building today{name}?', hello3: 'Where were we{name}?',
  hello4: "What's on your mind{name}?", hello5: 'Ready when you are{name}.', hello6: 'Where do we start{name}?',
  wrongCodeShort: 'That looks like the code from your email. The sign-in page gives a longer code.',
  wsStarting: 'starting',
  wsThinking: 'thinking',
  wsWorking: 'working',
  attach: 'Attach',
  stop: 'Stop',
  send: 'Send',
  record: 'Record a voice note',
  // The Action button's recording, on the Lock Screen and in the Dynamic Island.
  noteRecording: 'Recording', noteSending: 'Sending', noteSent: 'Sent', noteKept: 'Not sent yet. Open Divan to send it.',
  dictate: 'Dictate', dictateStop: 'Stop dictating', dictateHold: 'Hold to record a voice note instead',
  dictateFailed: 'Dictation stopped: {why}', dictateLost: 'Dictation lost the connection to the computer.',
  dictateShort: 'The connection dropped before the last words were written down. Check the end of the text.',
  // Divan's three places (src/shell.ts) and the two the app draws itself: the
  // Dashboard's shell and the Machine list.
  tabDashboard: 'Dashboard', tabChat: 'Chat', tabMachine: 'Machine',
  // the Dashboard's Composer and the line over every page (Divan 2/6)
  cmAsk: 'Ask', cmIce: 'Ice Box', cmNow: 'Start',
  cmAskHint: 'asks, starts nothing', cmIceHint: 'drops a card, starts nothing', cmNowHint: 'card goes straight to In Progress',
  cmMorning: 'Good morning.', cmAfternoon: 'Good afternoon.', cmEvening: 'Good evening.',
  cmNeeds: '{n} need you', cmNeedsOne: '1 needs you', cmNeedsNone: 'nothing needs you',
  cmWorking: '{n} working', cmWorkingNone: 'nothing working', cmStuck: '{n} stuck', cmStuckNone: 'nothing is stuck',
  cmTo: 'to', cmAddProject: '+ project', cmEmptyScope: 'empty = Hermes files it',
  cmPlaceholder: 'Tell Divan what to do.', cmLabel: 'Message to Divan', cmSend: 'Send',
  cmProject: 'Project', cmAgent: 'Agent', cmAccount: 'Account', cmModel: 'Model',
  cmAuto: 'auto', cmHermes: 'Hermes', cmNoAgent: 'No agent', cmOwnAccount: "This phone's computer",
  cmNoModel: 'none offered', cmLowQuota: 'low quota', cmReset: '{name} back to the default',
  cmClearScope: 'Clear {name}', cmMore: 'More options',
  // A model picker's row under a tool's first models that shows the rest.
  modelsMore: 'More',
  cmNeedsProject: 'A card needs a project: type @name or press + project.',
  cmStarting: 'starting a chat…', cmFiling: 'filing the card…', cmFiled: 'Filed in {col} on {project}.',
  cmNoComputer: 'No computer is connected.', cmNotOnHost: 'No paired computer has {project}.',
  cmAbout: '(This is about {project}.)',
  cmWorkingNow: 'Working now', cmQuiet: 'quiet {age}', cmQuietFor: 'Quiet for {age}. Nothing queued.',
  cmAsking: 'asking', cmYourCall: 'your call', cmStuckWord: 'stuck', cmYours: 'yours',
  cmMachines: 'machines', cmQuota: 'quota', cmLow: 'low', cmBackTo: 'Back to {place}', cmOpen: 'Open',
  cmSent: 'sent · {text}', cmNotSent: 'not sent · {text}', cmProjectsMeta: '{n} · {q} quiet',
  allProjects: 'All', overview: 'Overview', projects: 'Projects',
  dashProjects: '{n} projects', dashSorted: 'sorted by urgency',
  dashQueueNote: 'what this computer is working through',
  conversations: 'Conversations',
  dashChatsNote: 'every chat on this computer, including the ones put away',
  office: 'Office', dashOfficeNote: 'every agent at work, as a pixel office',
  officeDown: 'The office did not load', officeDownBody: 'Is the phone on the tailnet and the computer awake?',
  // The Dashboard itself (src/dashboard.ts): the four counters, the system line
  // in its three states, the questions only a person can answer, and what a
  // project card says. Every figure in here is counted somewhere; a figure with
  // no source has no string, because it is not drawn.
  cNeedsYou: 'Needs you', cStuck: 'Stuck', cRunning: 'Running',
  cUnknown: 'Unknown', cPaused: 'Paused', cDoneToday: 'Done today',
  exCoder: 'Coder', exBranch: 'Branch', exAssistant: 'Research', exYou: 'You', exNobody: 'Nobody',
  // the thin line under the project bar: which computers answered, and whether
  // there is any agent quota left
  sysMachines: '{n} machines', sysOneMachine: '1 machine', sysNoMachines: 'no computers paired',
  sysUnreachable: '{name} unreachable · {d}', sysUnreachableNever: '{name} never answered',
  sysUnreachableMany: '{n} machines unreachable',
  sysQuota: 'quota', sysQuotaLeft: '{p}% · resets {time}', sysQuotaBare: '{p}%',
  sysQuotaShort: 'quota {p}%', sysQuotaSpent: 'quota 0% · until {time}', sysQuotaOut: 'quota 0%',
  // …and what a machine going quiet costs the numbers above it
  dashPartly: 'partly as of {time}',
  dashStale: '{name} has not answered for {d}. {projects} runs there, so its numbers and agent states are from {time}. Everything else is live.',
  dashStaleBare: '{name} has not answered for {d}. Nothing was running there, so everything on this screen is live.',
  dashStaleMany: '{n} machines have not answered. What was running on them is as of {time}. Everything else is live.',
  // out of quota, which is a clock rather than a fault
  pausedTitle: 'Agents are paused until {time}', pausedTitleBare: 'Agents are paused',
  pausedBody: "Today's agent quota is used up. {n} agents stopped where they were and pick up again on their own in {d}.",
  pausedBodyOne: "Today's agent quota is used up. 1 agent stopped where it was and picks up again on its own in {d}.",
  pausedBodyNone: "Today's agent quota is used up. Nothing was running, and nothing new starts until it comes back.",
  pausedUsed: 'used 100%', pausedResets: 'resets {time}',
  // what needs a person, and the morning it does not
  needsYou: 'Needs you', agents: 'Agents',
  whoAsks: '? {who} asks', whoStopped: '■ {who} stopped', whoYours: '○ Your call',
  calmTitle: 'All clear. Nothing needs you.', calmDone: '{n} finished today',
  calmDoneOne: '1 finished today',
  // a project card: the two figures that exist, and nothing where the third
  // one's source is not connected
  pcStuck: '{n} stuck', pcAsking: '{n} asks', pcYours: 'yours', pcStale: 'stale {d}',
  pcPaused: '{n} paused', pcRunning: '{n} running', pcQuiet: 'quiet', pcNoAgents: 'no agents',
  plRunning: 'on {on} · {n} agents', plOneRunning: 'on {on} · 1 agent',
  plUnknown: 'on {on} · {n} agents, state unknown', plOneUnknown: 'on {on} · 1 agent, state unknown',
  plIdle: 'nothing running', plDormant: 'quiet for {d} days',
  pfFinished: 'finished · 7d', pfMoved: 'moved {d} ago', pfNeverMoved: 'no commits yet',
  pfLastSeen: 'last seen {time}', pfResume: 'resume {time}',
  dashEmpty: 'No projects yet',
  dashEmptyBody: 'Nothing has answered with a board. A computer shows its projects here once its daemon is new enough and it is reachable.',
  // Waiting on you (src/waiting.ts): everything that needs a person, across
  // every project and every computer, grouped by the kind of answer it needs.
  waitTitle: 'Waiting on you',
  waitAcross: 'Across {n} projects. Oldest first within each kind.',
  waitAcrossOne: 'All in one project. Oldest first.',
  wkQuestions: 'questions', wkDecisions: 'decisions', wkStuck: 'stuck', wkYours: 'yours',
  waitFrom: '{project} · {title} · on {machine}',
  // What a tap on a card does. `waitAnswer` is the one string here that is
  // never shown: an answer wears the question's own words, and this is the
  // name the button is known by rather than the words on it.
  waitAnswer: 'Answer', waitReply: 'Reply…', waitLook: 'Open live view', waitDone: 'Mark done',
  // HANDOVER §4.6: the title says the counts, and three groups.
  waitAnswerOne: '1 answer', waitAnswers: '{n} answers', waitTaskOne: '1 task', waitTasks: '{n} tasks',
  waitNothing: 'Nothing is waiting on you.',
  waitOldest: 'Oldest first. Everything else is moving on its own.',
  wgAsking: 'An agent is asking', wgDecision: 'A decision', wgPlate: 'On your plate',
  wgPlateNote: 'only you can do these',
  waitOpenTicket: 'Open ticket', waitComment: 'Comment', waitCommentBox: 'Add a comment',
  waitCommented: 'comment added', waitStillOpen: '{project} · Still open',
  waitWhere: '{project} · {title}',
  waitSending: 'sending…', waitSent: 'sent',
  waitNotSent: "Couldn't reach {machine}",
  waitCalm: 'Nothing is waiting on you',
  waitCalmBody: 'Every agent is either working or finished. A question, something that fell over, or a card that is yours to do lands here the moment it happens.',
  waitStale: '{machine} is not answering. This is the last thing it said.',
  // One product's own page (src/project.ts): the two lines at the top, the
  // block a product nothing has touched in weeks gets instead of them, the one
  // whose board is still empty. Every number in here is a count off the board,
  // and there is no string for an invented one.
  prNow: 'now', prWaiting: 'waiting',
  prNowOne: '{who} is on {title}, running on {machine}.',
  prNowOneBare: '1 agent is running on {on}.',
  prNowMany: '{n} agents are running on {on}.',
  prNowUnknownOne: '1 agent was running on {on}, which has not answered since {time}.',
  prNowUnknown: '{n} agents were running on {on}, which has not answered since {time}.',
  prNowUnknownBareOne: '1 agent was running on {on}, and nothing has been heard from it since.',
  prNowUnknownBare: '{n} agents were running on {on}, and nothing has been heard from it since.',
  prNowPausedOne: '1 agent on {on} is stopped until {time}: the quota ran out.',
  prNowPaused: '{n} agents on {on} are stopped until {time}: the quota ran out.',
  prNowPausedBareOne: '1 agent on {on} is stopped where it stood: the quota ran out.',
  prNowPausedBare: '{n} agents on {on} are stopped where they stood: the quota ran out.',
  prNowIdle: 'Nothing is running on {on}.',
  prWaitNothing: 'Nothing is waiting on you.',
  prWaitAsking: '{who} is waiting for an answer: {title}.',
  prWaitStuck: '{who} has stopped: {title}.',
  prWaitYours: 'Yours to do: {title}.',
  prWaitMany: '{n} things are waiting on you.',
  prStale: '{name} has not answered for {d}. What follows is as it was at {time}.',
  prStaleBare: '{name} has never answered, so part of this product is not on this page.',
  prStaleMany: '{n} of its machines have not answered. What follows is as it was at {time}.',
  prQuietTitle: 'Quiet for {n} days.',
  prQuietBody: 'No agents are running, nothing is queued, and the last commit was {d} ago.',
  prQuietBodyOne: 'No agents are running. One card is waiting on the board, and the last commit was {d} ago.',
  prQuietBodyCards: 'No agents are running. {n} cards are waiting on the board, and the last commit was {d} ago.',
  prNewTitle: 'A new board.',
  prNewBodyBare: 'Nothing is on it yet. A card needs a title and a couple of sentences to begin.',
  prNewFoot: 'Nothing starts by itself: a card runs when it is moved into In Progress.',
  // …and its board (src/board.ts): the four columns, and the mark on a card.
  // The column is where a person put the card; the mark is what the agent on it
  // is actually doing, which is why "Stuck" carries how long and "Done" says
  // which month it is holding rather than how many are in the archive.
  bdBoard: 'Board',
  bdIceBox: 'Ice Box', bdQueued: 'Queued', bdInProgress: 'In Progress', bdDone: 'Done',
  bdAsking: 'Asking you', bdYours: 'Waiting on you',
  bdStuck: 'Stuck {d}', bdStuckBare: 'Stuck',
  bdFailed: 'Failed {d}', bdFailedBare: 'Failed',
  bdRunning: 'Running {d}', bdRunningBare: 'Running',
  bdReviewed: 'Passed review', bdCancelled: 'Cancelled',
  bdPickedUp: 'Picked up',
  // The status word on a card and in In progress now (HANDOVER §3 dv-status).
  stAsking: 'asking', stTesting: 'testing', stRunning: 'running', stStuck: 'stuck', stFailed: 'failed',
  stPassed: 'passed', stCancelled: 'cancelled', stYours: 'yours', stNextUp: 'next up', stWaiting: 'waiting',
  stDone: 'done',
  bdHint: 'Hold a card and drop it on a tab to move it. In Progress starts it.',
  bdShowMore: 'Show {n} more',
  // A product's page (HANDOVER §4.2).
  pjChats: 'Chats', pjOpen: 'Open', pjInProgressNow: 'In progress now',
  pjSince: '{stage} since {date}', pjRunsOn: 'runs on {machines}',
  pjWhoSees: 'Who sees it', pjAdminsOnly: 'Admins only',
  pjAdminsOnlyOn: 'Only admins are told it is there. For everybody else it is not on the board, and their computers drop it within a minute.',
  pjAdminsOnlyOff: 'Everybody on this computer who uses the company board is told this product is there.',
  plNone: 'No board yet', plNoneBody: 'This computer has no Plane. Add a [plane] url and workspace to its config.toml.',
  plDown: 'Plane did not answer', plDownBody: 'Is the phone on Tailscale, and is the Plane computer awake?',
  plRetry: 'Try again',
  pjNoChats: 'No chat is filed under this project yet.',
  bdNothing: 'Nothing in this column.',
  bdDoneNote: 'The last month of finished work, out of {n}.',
  bdDoneNone: 'Nothing finished in the last month is on this phone. {n} in all.',
  // The company board (src/board.ts, app/board.tsx, app/board-item/[id].tsx).
  // Labels and names only: the board explains nothing. The activity's phrases
  // follow a name drawn before them ("Coder finished the build").
  boBacklog: 'Backlog', boInProgress: 'In progress',
  // planning (app/board.tsx's Backlog, the item's Type, Sprint, Epic and Parent)
  plBoard: 'Board', plType: 'Type', plSprint: 'Sprint', plEpic: 'Epic', plParent: 'Parent', plStory: 'Story', plTask: 'Task', plBug: 'Bug', plSubtask: 'Subtask',
  boState: 'State', boAssignee: 'Assignee', boPriority: 'Priority', boLabels: 'Labels',
  boUrgent: 'Urgent', boHigh: 'High', boMedium: 'Medium', boLow: 'Low',
  boFilters: 'Filters', boClear: 'Clear', boNewItem: 'New item', boNewLabel: 'New label',
  boPerson: 'Person', boDescription: 'Add description',
  boComment: 'Leave a comment', boWaitingFor: 'Waiting for {name}',
  boApprove: 'Approve', boReject: 'Reject', boReason: 'Reason',
  boCreated: 'created the item', boMoved: 'moved it to {column}',
  boAssigned: 'assigned it to {name}', boUnassigned: 'removed the assignee',
  boPrioritySet: 'set the priority to {priority}',
  boLabelsSet: 'set the labels to {labels}', boLabelsNone: 'removed the labels',
  boReqNew: 'asked to put it live', boReqApproved: 'approved the request', boReqRejected: 'rejected the request',
  boReqQueued: 'took it into the queue', boReqDone: 'put it live',
  boBuilt: 'finished the build', boBuildFailed: 'could not finish the build', boAsked: 'asked a question',
  boTestsPassed: 'passed the tests', boTestsFailed: 'found failing tests',
  boChecked: 'passed the check', boSentBack: 'sent it back',
  // …and carrying a card between those columns (src/drag.ts). The first four are
  // the one mono line above the cards while a card is in the air, and they say
  // "to start" only where the release actually starts a worker. The last three
  // are what the card says for five seconds after it lands — including the one
  // sentence a queue that would not take it leaves behind.
  dgHold: 'Drag onto a column above',
  dgOpen: 'Hold to open {col}',
  dgBack: 'Release to leave it where it is',
  dgDrop: 'Release · position {n} of {of}',
  dgStart: 'Release to start · position {n} of {of}',
  dgStartBare: 'Release to start',
  dgRelease: 'Release',
  dgStarted: 'Started · {who}',
  dgMoved: 'Moved to {col}',
  dgNoStart: 'Moved, but nothing started: {why}',
  dgNoMove: "Couldn't move it: {why}",
  dgUndo: 'Undo',
  // one card, opened (src/card.ts): its three faces, the list under the human
  // one, and the log the live one draws. The frames' `Created by` and `Drafted
  // by Divan` lines have no source on the wire and no string here.
  caHuman: 'Human', caAgent: 'Agent', caLive: 'Live',
  caTicket: 'Ticket', caInColumn: '#{n} in column', caOnMachine: 'on {machine}',
  caExecutor: 'Executor', caCreated: 'Created', caUpdated: 'Updated', caBranch: 'Branch',
  caBrief: 'Agent brief', caBriefBare: 'nothing written yet',
  caCriteria: '{n} criteria', caOneCriterion: '1 criterion',
  caCommands: '{n} commands', caOneCommand: '1 command',
  caFiles: '{n} files', caOneFile: '1 file',
  caActivity: 'Activity',
  caPickedUp: '{who} picked it up on {machine}', caAsked: '{who} asked you something',
  caStopped: '{who} stopped', caFell: 'The run fell over', caPassed: 'It passed review',
  caCancelled: 'The run was cancelled',
  caMoved: 'Moved to {col}', caMade: 'The card was written',
  // the agent face: the brief, as the machine gets it
  caGoal: 'GOAL', caDoneWhen: 'DONE WHEN', caTest: 'TEST', caConstraints: 'CONSTRAINTS',
  caFiles2: 'FILES', caNotes: 'NOTES TO THE AGENT',
  caNoBrief: 'No brief on this card',
  caNoBriefBody: 'Nothing has been written for a machine to work from. The card is its title and its own sentences, which is enough to start a person on it.',
  caBriefQuiet: '{machine} is not answering',
  caBriefQuietBody: 'The brief lives on the computer the card is on. What this page can still show is on the Human tab.',
  // the live face: what it is doing right now, and the one line you can say
  caNow: 'now: {text}', caYouSaid: 'you: \u201C{text}\u201D',
  caSay: 'Say one sentence to {who}\u2026',
  caSayFoot: 'It reads this at its next step. The run does not stop.',
  caSayNobody: 'Nothing is running on this card, so there is nobody to say it to.',
  caRunning: 'running {d}',
  caLiveQuiet: 'Nothing is being written',
  caLiveQuietBody: 'No worker is printing anything on this card right now.',
  // HANDOVER §4.4: one ticket on one page.
  tkAsking: 'The agent is asking', tkStopped: 'The agent stopped', tkReply: 'Reply',
  tkAnswered: 'answered', tkNoSentences: 'Nobody has written the sentences for this one yet.',
  tkSay: 'Say one sentence to the agent',
  tkAgentFace: 'Agent face', tkAgentFaceNote: 'goal, done when, tests, files',
  tkGoal: 'Goal', tkDoneWhen: 'Done when', tkTest: 'Test', tkFiles: 'Files',
  tkConstraints: 'Constraints', tkNotes: 'Notes', tkNone: '—',
  tkColumn: 'Column', tkMachine: 'Machine', tkAlone: 'Runs alone', tkOff: 'off',
  tkNotYet: 'not settable yet', tkOpened: 'Opened', tkHand: 'Hand this card to somebody else',
  tkWholeRun: 'The whole run', tkShowAll: 'Show all {n} steps', tkShowLess: 'Show the latest',
  tkBack: 'Back',
  caGone: 'That card is not on any board any more',
  caGoneBody: 'It may have been deleted, or the computer it was on has not answered yet.',
  // the fastest screen (src/compose.ts): a title, two or three sentences, and
  // two buttons. There is no string here for an executor or a brief, because
  // there is no field for one.
  ntAdd: '+ ticket', ntNew: 'New ticket',
  ntStartNow: 'Start now', ntCreate: 'Create', ntPutIn: 'Put it in', ntTitle: 'Title', ntSentences: 'Two or three sentences',
  ntTitleHint: 'What is it?',
  ntSummaryHint: 'Two or three sentences, or none.',
  ntLater: 'executor & agent brief: later, or drafted by Divan',
  ntCount: '{n} / {max}',
  ntIceBox: 'Add to Ice Box', ntQueued: 'Queue it',
  ntOn: 'on {machine}',
  ntQuiet: '{machine} has not answered lately. Filing it will say whether that stuck.',
  ntNotFiled: "Couldn't write it down on {machine}",
  ntNowhere: 'Nowhere to put a card yet',
  ntNowhereBody: 'No paired computer has answered with a product on it, so there is no board for this to land on.',
  mTitle: 'Machine', mSubtitle: 'Infrastructure. Nothing here needs you.',
  mMachines: 'Machines', mMachinesNote: '{n} paired',
  mAllReachable: 'all reachable', mUnreachable: '{n} unreachable',
  mAgents: 'Agents', mAgentsNote: 'the agents this computer can start',
  mScreen: 'Remote screen', mScreenNote: 'watch this computer, and take it over',
  mAccounts: 'Accounts & sign-ins', mAccountsNote: 'the tools this computer is signed in to',
  mPool: 'Account pool', mPoolNote: 'several sign-ins driven as one',
  mCall: 'Call', mCallNote: 'talk to this computer out loud',
  mSettings: 'Settings', mSettingsNote: 'appearance, security, notifications',
  mExecutors: 'Executors', mExecutorsNote: '{n} who can do work',
  // HANDOVER §4.9: the four tabs, and the pages under each.
  mTerminal: 'Terminal',
  mUnder: 'Also under {tab}', sgMore: 'more',
  pickComputer: 'Computer', tabComputers: 'Computers', tabAccounts: 'Accounts', sgThisPhone: 'this phone',
  stAbout: 'About', stAboutNote: '{os} · daemon {v} · up {up} · {n} running',
  maOnline: 'online', maRunningList: 'Running {n}: {list}.', maNothingRunning: 'Nothing running.',
  maWasRunning: 'Was running {n}: {list}.', maNothingWas: 'Nothing was running.',
  maStale: 'What it last reported may be stale.', maNeverSaid: 'It has never answered, so there is nothing to show.',
  maSeen: 'seen {d}', maLastSeen: 'last seen {d}', maJustNow: 'just now', maNeverSeen: 'never seen',
  maLeftOfPlan: 'left of the plan', maLow: 'low', maNoWindow: 'No plan window measured yet.',
  maAllUp: 'All {n} reachable.', maSomeUp: '{up} of {n} reachable.', maOneUp: 'Reachable.',
  maEnough: 'Enough quota to start work.', maThin: 'Quota is low.', maOut: 'No quota left.',
  tmNote: 'Every chat on this computer, and the ticket queue.', tmNone: 'No chat on this computer yet.',
  tmIdle: 'idle', tmWorking: 'working', tmAsking: 'needs approval',
  tmShell: 'Shell', tmChats: 'Chats', tmOpening: 'Opening a shell on {name}…',
  scrStillAsking: 'Still asking this computer what it allows…',
  scrNoScreen: 'There is no screen to show on this computer.',
  scrOnlyWatched: 'This computer cannot be controlled from here, only watched.',
  scrControlOff: 'Remote control is off on this computer. Turn it on to tap, type and paste.',
  scrNotThrough: 'That did not go through',
  scrClipboardNotSet: 'The clipboard could not be set',
  scrPasted: 'Pasted {n} characters',
  scrClipboardEmpty: 'Your clipboard is empty — pasted what the computer had',
  scrCopyNotBack: 'The copy did not come back',
  scrControlNotOn: 'Could not turn control on',
  scrPaste: 'Paste',
  scrCopyFromRemote: 'Copy from remote',
  scrKeys: 'keys',
  scrWhyNoControl: 'Why control is unavailable',
  scrTurnOn: 'Turn on',
  scrNote: 'Screen note',
  scrTypeOnto: 'Type onto the computer',
  tmShellState: 'Shell state',
  tmKeyEscape: 'Escape',
  tmKeyTab: 'Tab',
  tmKeyControl: 'Control',
  tmKeyLeft: 'Left arrow',
  tmKeyUp: 'Up arrow',
  tmKeyDown: 'Down arrow',
  tmKeyRight: 'Right arrow',
  tmKeyPipe: 'Pipe',
  tmKeyTilde: 'Tilde',
  clWhoseChats: 'Whose chats',
  afOpenLink: 'Open the link, finish the request, then confirm below.',
  afCouldNotOpen: 'Could not open this link.',
  afUnsafeLink: 'Unsupported or unsafe link. Deny this request.',
  afChooseOrType: 'Choose an option or type your answer',
  afUnsupportedForm: 'Unsupported input form. Deny this request and ask the agent to use a supported form.',
  afCompleted: 'I have completed the request',
  afSubmit: 'Submit answers',
  chatlistBackground: 'Background',
  tmEnded: 'The shell ended.', tmNewShell: 'New shell', tmFailed: 'The shell did not open.',
  tmRetry: 'Try again', tmHideKeyboard: 'Hide keyboard', tmNoComputer: 'No computer connected.',
  stNewChats: 'new chats', sgNotifyWhen: 'notify me when', ncSheetTitle: 'New chats start with',
  ncChipsNote: 'Any chat can still change these from its own chips.', sgTools: 'tools', mTickets: 'Tickets',
  stDefaultFolder: 'Default folder',
  stLaunchHost: 'Computer on launch',
  stFirstRoot: 'First root',
  stOwnAccount: "This computer's account", stNoModel: 'none offered yet',
  // HANDOVER §4.8: one conversation, filed by Hermes.
  chTalk: 'Talk to Hermes', chNoneYet: 'No conversation yet.',
  chGoDetails: 'Go details', chGoDetailsOf: 'Go to ticket #{n} details', chCardOpen: 'Ticket #{n}',
  // A ticket filed from this chat ended (docs/ticket-notices.md); the words match the web.
  tnDone: 'Done', tnBlocked: 'Needs an answer', tnFailed: 'Failed', tnCiRed: 'CI red', tnFromQueue: 'From the queue', tnToldBelow: 'What came of it is in the reply below.', tnQueued: 'queued', tnSendNow: 'Send now',
  tnHeld: 'Your message is on hold during brief maintenance. It will start automatically in about 1-2 minutes.',
  tnNoReport: 'No report came with it.', tnReport: 'Ticket #{n} report',
  // The pill on a finished ticket's row in a chat (src/task-row.ts); the others are the
  // notice's two words above and the board's bdCancelled.
  trCompleted: 'Completed',
  // A message another agent's chat sent here (`divan chat send`); the words match the web.
  anNote: 'Note from {name}', anSomeone: 'another agent',
  dayToday: 'today', dayYesterday: 'yesterday',
  // Machine › Machines (Mobile11 S15): one card per computer, and the quota
  // that belongs to the account rather than to any of them over the top.
  maTitle: 'Machines', maPair: '+ Pair',
  maQuota: 'Agent quota', maQuotaLeft: '{p}% left', maQuotaNone: 'none left',
  maResets: 'resets {time} · in {d}',
  maReachable: 'reachable', maUnreachable: 'unreachable', maNever: 'never answered',
  maAgo: '{d} ago', maLastContact: 'last contact',
  maTasks: '{n} tasks', maOneTask: '1 task', maIdleTasks: 'idle',
  maOneTaskUnknown: '1 task · unknown', maUnknownTasks: '{n} tasks · unknown',
  maRunning: 'running',
  maScreen: 'Screen', maRetry: 'Try again',
  maUse: 'Use this machine', maCurrent: 'current', maPairThis: 'Pair to use',
  maNotPaired: 'Not paired with this phone yet: pair it to switch to it.',
  maPicker: 'Computer picker', maPickerNote: 'which one this phone is holding, and where it answers',
  maNone: 'No computer is paired', maNoneBody: 'Nothing has been paired with this phone yet, so there is no machine to show.',
  // Machine › Executors (Mobile11 S14): everyone who can do work, grouped by
  // kind, each saying what it is on and whether it can be.
  exTitle: 'Executors',
  exgCoders: 'Coders', exgCodersNote: 'write code, run tests, open PRs',
  exgBranch: 'Branch agents', exgBranchNote: 'one per branch, often overnight',
  exgHouse: 'Assistant and you', exgYou: 'You',
  exBusy: 'busy', exIdle: 'idle', exUnavailable: 'unavailable', exNWaiting: '{n} waiting',
  exSilent: '{what} · {machine} not reachable', exNoQuota: '{what} · no quota left',
  exNoQuotaBare: 'no quota left', exMachineSilent: 'machine silent',
  exNothing: 'Nothing assigned', exNothingWaiting: 'Nothing waiting', exNoMachine: 'no machine',
  exNone: 'Nobody can do any work yet',
  exNoneBody: 'No computer is paired, so there is no worker to hand a ticket to.',
  // the ustabasi wall: the queue that works while nobody is watching
  ustabasi: 'Ustabasi',
  queueRunning: '{n} running', queueRed: '{n} waiting on you', queueNothingRed: 'nothing waiting on you',
  queueNeverTicked: 'never ticked', queueTicked: 'ticked {d} ago', queueSilent: 'silent for {d}',
  queuePaused: 'paused until {time}',
  queueEmpty: 'Nothing in the queue', queueEmptyBody: 'No ticket on this computer right now.',
  queueNone: 'No queue on this computer', queueNoneBody: 'This computer does not run the ustabasi ticket queue.',
  queueOld: 'This computer cannot show the queue',
  queueOldBody: 'Its daemon is older than this screen. Update the computer and the wall appears.',
  queueUnreachable: 'The queue did not answer',
  // A status is a word, not a token. Blocked and failed are the same word
  // because they are the same thing to the person reading: the ticket is not
  // moving until he says something. Their colours differ — one stopped to ask,
  // the other fell over — and the line under the title says which.
  tsRunning: 'working', tsBlocked: 'waiting on you', tsFailed: 'waiting on you',
  tsDone: 'done', tsQueued: 'queued', tsCancelled: 'cancelled',
  ticketAnswer: 'Answer it', ticketInState: '{d} in this state', ticketNoEvents: 'no events yet',
  ticketNoteCount: '{n} notes', ticketOneNote: '1 note', ticketRound: '{stage} r{round}',
  // What a card counts, which is only what is countable. No percentage.
  ticketOpen: 'open {d}', ticketTook: 'took {d}', ticketThisRound: '{d} in this round',
  ticketCommits: '{n} commits', ticketOneCommit: '1 commit',
  ticketAbout: 'What this ticket is doing',
  reportTitle: 'Report', reportVerifier: 'verifier · {v}', reportCut: 'cut short', reportFailed: 'The report did not come: {e}',
  inboxTitle: 'Inbox', inboxEmpty: 'Nothing from the queue yet.', inboxNew: '{n} new', inboxAllRead: 'all read',
  inboxAgo: '{d} ago', inboxNote: 'What the queue sent',
  kindDone: 'done', kindBlocked: 'asks you', kindFailed: 'failed', kindReminder: 'still waiting',
  kindLimit: 'usage limit', kindDeadline: 'past its deadline', kindDeadman: 'queue stopped',
  groupCount: '{n}',
  // the ticket's own page: the steps, the criteria, and the rest of the card
  detailTitle: 'Ticket #{id}',
  detailSteps: 'Steps', detailStepsNone: 'Nothing has been handed to anybody yet.',
  detailStepNow: 'running now', detailStepOn: '{model} · {account}', detailStepPid: 'pid {pid}',
  detailStepStopped: 'stopped', detailStepRejected: 'sent back',
  detailCriteria: 'Done when', detailCriteriaNone: 'The card names no criteria.',
  detailUnjudged: 'not judged yet',
  detailVerdictLine: 'verifier round {round}: {verdict}',
  detailAsked: 'What was asked for', detailAsking: 'What it is waiting for',
  detailNotes: 'Notes', detailNoteFrom: '{who}',
  detailOpenChat: 'Watch it work', detailBranch: 'branch',
  // the chat page: the run's own log, as it is written
  runLive: 'working now', runOver: 'this run has ended',
  runThinking: 'Thinking', runClipped: 'cut here',
  runEnded: 'The run ended.', runEndedBadly: 'The run ended badly.',
  runJumped: 'There was more than a page of this. Jumped to the end.',
  runNothing: 'Nothing has run on this ticket yet',
  runNothingBody: 'Nobody has been handed it. When a worker picks it up, what it prints appears here.',
  runNoLog: 'This run left nothing behind',
  runNoLogBody: 'Its working directory has no log in it any more.',
  runOldHost: 'This computer cannot show the run',
  runOldHostBody: 'Its daemon is older than this screen. Update the computer and the run appears.',
  runNoQueueBody: 'This computer does not run the ustabasi ticket queue.',
  ticketNoteRefused: 'The queue refused that note',
  ticketGone: 'That ticket is not in the queue any more',
  ticketGoneBody: 'It may have been cancelled, or this phone is looking at another computer.',
  // an opened ticket, which is a conversation: who is speaking, what the queue
  // says back, and the question a stopped worker ends on
  voiceYou: 'You', voiceWorker: 'Worker', voiceVerifier: 'Verifier',
  voiceTriage: 'Triage', voiceSupervisor: 'Supervisor',
  askStopped: 'I stopped here, because there is something I need from you.',
  askFailed: 'This one fell over and I could not get myself past it.',
  askCloseStopped: 'Can you sort that out, or tell me another way round it?',
  askCloseFailed: 'What do you want me to do with it?',
  askSilentStopped: 'I have stopped and I am waiting on you, but I left no note saying what for. Can you tell me how to carry on?',
  askSilentFailed: 'This one fell over and it left nothing behind saying why. Do you want me to run it again?',
  stateRunning: 'Still on it — {ev}', stateRunningBare: 'Still on it: {stage}, round {round}.',
  stateQueued: 'Waiting for a free slot — {ev}', stateQueuedBare: 'Waiting for a free slot. Nothing has started yet.',
  stateDone: 'Finished — {ev}', stateDoneBare: 'Finished.',
  stateCancelled: 'Cancelled — {ev}', stateCancelledBare: 'Cancelled.',
  stateNothing: 'Nothing has happened here yet.',
  noteHintStopped: 'This goes back in the queue with your answer, straight away.',
  noteHintClosed: 'This ticket is closed — the note is kept on it.',
  noteHintWorking: 'It is working; the note is picked up at the next stage boundary.',
  ticketAnswerBox: 'Answer #{id}…', ticketToday: 'Today {time}',
  ticketDetails: 'Details', ticketOneCriterion: '1 criterion', ticketCriteria: '{n} criteria',
  ticketMore: 'The rest of this report', ticketLess: 'Less',
  // redesign
  loginNewLink: 'New link',
  // The screens Divan never drew a frame for, carried into its language: the
  // words the new arrangement needs and the old one did not. The group names
  // are lowercase because Web15 W18's are — a group is a label on a run of
  // rows, not a heading over a section.
  hostRemoving: 'removing…',
  pairScanBack: 'Scan instead', pairConnecting: 'Connecting…',
  asLoading: 'asking the computer…',
  asNone: 'Nothing to add yet',
  asNoneBody: 'This computer lists no agent anywhere it can reach, so there is nothing here to install.',
  asSourceFailed: 'This source did not answer', asUnreachable: 'unreachable',
  aiUnknown: 'That agent is not in the store',
  aiUnknownBody: 'Nothing this computer can reach lists it, so there is nothing here to install. It may have been taken out of the source it came from.',
  acSignedIn: '{n}/{of} signed in', acSignedInOne: 'signed in', acLoading: 'asking the computer…',
  acShare: 'Share with everyone', acUnshare: 'Stop sharing',
  acShareTitle: 'Share {name} with everyone?',
  acShareBody: 'Everyone on this Mac gets this sign-in in their own Divan, and their chats use its plan.',
  acShareGeminiBody: 'Everyone on this Mac gets this Google sign-in and its plan. It also gives them this Google account\'s Cloud access, and only removing Gemini CLI\'s access in the Google account takes it back. Use a Google account with no Cloud projects or billing.',
  acShareSome: 'Not everyone was reached',
  acSharedWith: 'Shared with {names}', acSharedEveryone: 'Shared with everyone',
  acShowSignedOut: 'Signed out ({n})', acHideSignedOut: 'Hide signed out',
  sgComputers: 'computers', sgSoftware: 'software', sgAccounts: 'accounts and sign-ins',
  sgDefaults: 'what a new chat starts as', sgSecurity: 'security', sgNotifications: 'reaching you',
  sgHost: 'the computer itself', sgChats: 'chats',
  autoArchive: 'Archive idle chats',
  autoArchiveOff: 'Off', autoArchiveH: '{n} hours', autoArchiveD: '{n} days', autoArchive1D: '1 day',
  sgDefaultsNote: 'used by the pen button, and by nothing already running',
  sgCheckout: 'This checkout', sgAuto: 'Follows main by itself',
  sgBlocked: 'Cannot update', sgWaiting: 'Waiting to be pulled',
  // the design gallery, which only a development build can reach
  devSection: 'Development', divanParts: 'Divan parts',
  // a link shared to Divan from another app (src/share.ts)
  shareNoLink: 'No link to open', shareNoLinkBody: 'What was shared has no web link in it, so no chat was opened.',
  sharePair: 'Pair a computer first', sharePairBody: 'The link you shared is kept. Pair Divan with your computer and it opens in a new chat.',
  shareWait: 'Link kept', shareWaitBody: "Divan isn't connected to {host} yet. The link opens in a new chat as soon as it is.",
  shareFailed: "Couldn't open the link", shareDiscard: 'Discard link',
  // a captcha an agent handed over (app/captcha.tsx)
  capTitle: 'Captcha',
  capDone: 'Done', capGiveUp: 'Give up',
  capSolved: 'Solved. The agent carries on.', capClosed: 'This captcha is no longer waiting.',
  capWaiting: 'Waiting for the box…',
  // a handover in the chat: a captcha, a site sign-in or a code (src/components/handover.tsx)
  hoCaptcha: 'A captcha for you to solve', hoLogin: 'A sign-in for you', hoCode: 'A code for you to enter',
  hoLoginTitle: 'Sign in', hoCodeTitle: 'Code',
  hoKeyboard: 'Keyboard', hoPaste: 'Paste',
  hoExpand: 'Full screen', hoSolved: 'Captcha solved', hoSignedIn: 'Signed in', hoCodeIn: 'Code entered',
  hoGaveUp: 'Given up', hoTimedOut: 'Nobody came in time', hoDropped: 'Ended when the computer restarted',
  errStaleFrame: 'That frame has expired. Wait for a fresh frame.',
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
  errNoSuchItem: 'That item is not on the board any more.',
  errNoSuchProject: 'There is no such project.',
  errNoTerm: 'That terminal has ended.',
  errNotAllowed: 'That is not yours to change.',
  errNotAsking: 'The agent is not asking anything now.',
  errPeerIsSelf: 'That link is for this computer.',
  errScreenFailed: 'The screen could not be reached.',
  errTermBusy: 'The terminal is not reading its input.',
  errTermUnsupported: 'A terminal is not available on this computer.',
  errTooLarge: 'That is too large.',
  errTooManyTerms: 'Too many terminals are open.',
  errUnsupported: 'That is not supported on this computer yet.',
  errWrongProvider: 'That sign-in belongs to a different tool.',
  couldNotSendRetry: 'Could not send. Please try again.',
  // the language setting (Settings)
  sgLanguage: 'language', language: 'Language', langSystem: 'System', langEn: 'English',
  // audit: language-data — each language is named in its own words in the language picker
  langTr: 'Türkçe',
  // audit: end-language-data
  // passwords (Settings › more › Passwords): the vault the computer signs in to
  pwTitle: 'Passwords',
  pwLocked: 'Passwords are locked', pwLockedBody: 'They open for 10 minutes with this phone\'s own lock.',
  pwUnlockReason: 'Open your passwords',
  pwSearch: 'Search names, usernames, addresses', pwAdd: '+ Add', pwNew: 'New password', pwEdit: 'Edit',
  pwName: 'Name', pwUsername: 'Username', pwPassword: 'Password', pwAddress: 'Address', pwNotes: 'Notes',
  pwCopy: 'Copy', pwShow: 'Show', pwHide: 'Hide', pwGenerate: 'Generate', pwOpenAddress: 'Open address',
  pwShared: 'Shared', pwShareWith: 'Share with', pwOnlyMe: 'Only me', pwShareFixed: 'An item stays where it was saved.',
  pwNotesHidden: 'shown with the password', pwNotesKept: 'Could not read the notes; they stay as they are.',
  pwKeep: 'empty keeps the current one', pwSaving: 'Saving…',
  pwNoRandom: 'This phone gave no secure random numbers, so nothing was generated.',
  pwTrash: 'Move to trash', pwTrashTitle: 'Move “{name}” to the trash?',
  pwTrashBody: 'It goes to the trash on the vault server, where it can still be restored.',
  pwEmpty: 'No passwords yet', pwEmptyBody: 'What you add here is saved in the vault this computer signs in to.',
  pwNoMatch: 'Nothing matches “{q}”.', pwNotSetUp: 'No password vault on this computer',
  pwNotSetUpBody: "It is set up under [vault] in the computer's config.toml.",
  pwUnreadable: '{n} unreadable, left out', pwOfflineCopy: 'offline · the last copy, read only',
  pwGone: 'This item is not in the vault any more.',
  // the vault's error codes (daemon/divan/vault.py), in words for a person rather than a developer
  errVaultNotSetUp: 'There is no password vault on this computer.',
  errVaultUnreachable: 'The password vault cannot be reached.',
  errVaultAuth: "This computer's vault account could not be opened.",
  errVaultNoPassword: "The vault's master password is not saved on this computer.",
  errVaultKdf: 'This vault account is protected in a way Divan cannot open yet.',
  errVaultMissing: 'This item is not in the vault any more.',
  errVaultReadOnly: 'You can only view this item, not change it.',
  errVaultHidden: "This item's password is hidden from you.",
  errVaultInvalid: 'The vault did not accept this item as it is.',
  errVaultRefused: 'The vault server refused this.',
  errVaultCrypto: 'This item could not be opened with this account.',
  errVaultLocked: 'This phone was paired with a link a browser used too. Pair it again with one of its own.',
  // Composed lines: counts, ages and sentences built around a figure.
  scrCouldNotAsk: 'Could not ask the computer about its screen',
  scrClipboardTooLong: 'That is {n} characters; the clipboard takes {max} at most.',
  scrRemoteClipboardEmpty: "The computer's clipboard is empty",
  scrCopiedToPhone: 'Copied {n} characters to this phone',
  scrCutShort: ' (cut short)',
  scrCouldNotRead: 'The screen could not be read. Is the computer locked?',
  scrScreenOf: 'screen {n}/{of}',
  scrNoScreenHere: 'no screen here',
  scrWatchingOnly: 'You are watching. Turn control on to click and type.',
  maSeenJustNow: 'seen just now',
  maLastSeenJustNow: 'last seen just now',
  maSeenAgo: 'seen {d} ago',
  maLastSeenAgo: 'last seen {d} ago',
  clGroupMenu: 'Group menu: {title}',
  clNewChatIn: 'New chat in {title}',
  mdPhotoNamed: 'photo {name}',
  mdVideoNamed: 'video {name}',
  win5h: '5-hour',
  winWeekly: 'weekly',
  winWeeklyOpus: 'weekly Opus',
  winWeeklySonnet: 'weekly Sonnet',
  secOpenai: 'OpenAI key',
  secAnthropic: 'Anthropic key',
  secGithub: 'GitHub token',
  secAws: 'AWS key',
  secGoogle: 'Google key',
  secStripe: 'Stripe key',
  secResend: 'Resend key',
  secPosthog: 'PostHog key',
  secNotSaved: ' (not saved)',
  nTok: '{n} tok',
  durSec: '{n}s',
  secSentry: 'Sentry token',
  secSlack: 'Slack token',
  secTelegram: 'Telegram bot token',
  secJwt: 'token',
  secPem: 'private key',
  secSecret: 'secret',
  secPassword: 'password',
  secAppPassword: 'app password',
  tmShellEndedLine: 'shell ended',
  tmShellEndedWith: 'shell ended with {code}',
  shNoFolder: 'No folder to open a chat in',
  unitWeek: 'w',
  unitMonth: 'mo',
};
export type Key = keyof typeof en;

/** The languages the app can be shown in, and the setting that picks one.
 *
 *  English is this file. Every other language is the computer's language pack
 *  `<lang>/app/i18n.json` (`{"strings": {key: text}}`, delivered by `lang.get`
 *  and kept by lang.ts), never this repository: it is English only. A key the
 *  pack does not carry, or carries empty, falls back to English one key at a
 *  time, so a pack that is behind the table still shows every screen.
 *
 *  `system` follows the computer's `default_lang` when it has one
 *  (`setComputerLang`, from `hello`), else the phone's own language
 *  (`setDeviceLocale`, read once at launch by the root layout); before anything is set the app is English, which
 *  is also what every test sees. */
export type Lang = 'en' | 'tr';
export type LangPref = 'system' | Lang;
export const LANG_PREFS: LangPref[] = ['system', 'en', 'tr'];
/** The packs a language's words are read from, in order. `app/i18n-talk` is
 *  the call screen's own pack, kept apart so the live call never waits on the
 *  big one; a key in both reads `app/i18n`. */
const PACKS = ['app/i18n', 'app/i18n-talk'];

let pref: LangPref = 'system';
let device = 'en';
let computer: Lang | null = null;
let langVersion = 0;
const langListeners = new Set<() => void>();

function langChanged(): void {
  langVersion++;
  for (const l of langListeners) l();
}

/** Whether a stored value is a language setting. */
export function isLangPref(v: unknown): v is LangPref {
  return v === 'system' || v === 'en' || v === 'tr';
}

/** The language setting: System, English or Turkish. */
export function setLangPref(p: LangPref | null | undefined): void {
  const next = isLangPref(p) ? p : 'system';
  if (next === pref) return;
  pref = next;
  langChanged();
}

export function langPref(): LangPref {
  return pref;
}

/** The phone's own language, as a BCP 47 tag (`tr-TR`, `en-US`), for `system`. */
export function setDeviceLocale(tag: string | null | undefined): void {
  const next = String(tag || 'en');
  if (next === device) return;
  device = next;
  langChanged();
}

/** The connected computer's `default_lang` (host_info), what `system` opens in when set. */
export function setComputerLang(v: unknown): void {
  const next: Lang | null = v === 'en' || v === 'tr' ? v : null;
  if (next === computer) return;
  computer = next;
  langChanged();
}

/** The language a setting comes to on this phone. */
export function resolveLang(p: LangPref = pref, deviceTag: string = device, home: Lang | null = computer): Lang {
  if (p !== 'system') return p;
  if (home) return home;
  return /^tr(?:[-_]|$)/i.test(deviceTag) ? 'tr' : 'en';
}

/** The language the app is shown in now. */
export function activeLang(): Lang {
  return resolveLang();
}

/** The locale dates, times and numbers are written in: the chosen language's. */
export function locale(): string {
  return activeLang() === 'tr' ? 'tr-TR' : 'en-US';
}

/** A number that changes whenever the language or its words do (with `onLang`,
 *  for `useSyncExternalStore`). */
export function langVersionNow(): number {
  return langVersion * 100003 + packsVersion();
}

/** Call `fn` whenever the language setting, the phone's language or a pack changes. */
export function onLang(fn: () => void): () => void {
  langListeners.add(fn);
  const off = onPacks(fn);
  return () => { langListeners.delete(fn); off(); };
}

/** The word a language pack has for `key`, or undefined. */
export function packText(lang: string, key: string): string | undefined {
  for (const name of PACKS) {
    const strings = pack<{ strings?: Record<string, unknown> }>(lang, name)?.strings;
    const v = strings && typeof strings === 'object' ? strings[key] : undefined;
    if (typeof v === 'string' && v) return v;
  }
  return undefined;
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
  install_running: 'errInstallRunning', npm_missing: 'errNpmMissing', brew_missing: 'errBrewMissing', install_timeout: 'errInstallTimeout',
  install_failed: 'errInstallFailed', install_no_cli: 'errInstallNoCli',
  account_gone: 'errAccountGone', account_provider: 'errAccountProvider', default_account: 'errDefaultAccount',
  cli_missing: 'errCliMissing', too_many_logins: 'errTooManyLogins', no_pending_login: 'errNoPendingLogin',
  no_login_session: 'errNoLoginSession', no_code_needed: 'errNoCodeNeeded',
  login_timeout: 'errLoginTimeout', login_incomplete: 'errLoginIncomplete', bad_code: 'errBadCode',
  wrong_account: 'errWrongAccount',
  duplicate_label: 'errDuplicateLabel', empty_label: 'errEmptyLabel',
  store_busy: 'errStoreBusy', not_an_agent: 'errNotAnAgent', needs_token: 'errNeedsToken',
  needs_own_account: 'errNeedsOwnAccount',
  unknown_agent: 'errUnknownAgent', agent_not_removable: 'errAgentKeep', key_required: 'errKeyRequired', unknown_method: 'errUnknownMethod',
  cwd_outside: 'errCwdOutside', no_such_folder: 'errNoSuchFolder', no_chat: 'errNoChat',
  empty_message: 'errEmptyMessage', no_pending_approval: 'errNoPendingApproval',
  approval_expired: 'errApprovalExpired', approval_dropped: 'errApprovalDropped', approval_answered: 'errApprovalAnswered',
  terminal_disabled: 'errTerminalDisabled',
  restarting: 'errRestarting', held: 'tnHeld', no_supervisor: 'errNoSupervisor', not_restarting: 'errNotRestarting',
  bad_ticket: 'errBadTicket',
  vault_not_set_up: 'errVaultNotSetUp', vault_unreachable: 'errVaultUnreachable', vault_auth: 'errVaultAuth',
  vault_no_password: 'errVaultNoPassword', vault_kdf: 'errVaultKdf', vault_missing: 'errVaultMissing',
  vault_read_only: 'errVaultReadOnly', vault_hidden: 'errVaultHidden', vault_invalid: 'errVaultInvalid',
  vault_refused: 'errVaultRefused', vault_crypto: 'errVaultCrypto', vault_locked: 'errVaultLocked',
  // `ustabasi_refused` is deliberately absent: the queue's CLI answers in its
  // own words ("ustabasi is not installed on this machine", "note too long"),
  // and a sentence of ours in its place would say less than it does. So is
  // `request_refused`, the same of the tool that keeps the requests.
};

/** Daemon error codes whose English text is already the best thing to show
 *  (it names the agent, the number, the platform): in English it is shown as
 *  sent, as before; in another language this general sentence is read from the
 *  pack, and the daemon's English only where the pack has none. */
const ERR_GENERAL: Record<string, Key> = {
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
  bad_key: 'errBadKey',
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
  busy: 'errBusy',
  cancelled: 'errCancelled',
  character_taken: 'errCharacterTaken',
  cleanup_failed: 'errCleanupFailed',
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
  no_such_item: 'errNoSuchItem',
  no_such_project: 'errNoSuchProject',
  no_term: 'errNoTerm',
  not_allowed: 'errNotAllowed',
  not_asking: 'errNotAsking',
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
  return fallback || (general ? t(general) : t('error'));
}

/** What an answer that did not go through says. A request the daemon no longer
 *  holds says why — timed out, dropped by a restart — since trying again cannot
 *  help; only a send that never arrived is worth another press. */
export function sendError(e: any): string {
  return e?.code && e.code !== 'offline' ? errText(e.code, e.message) : t('couldNotSendRetry');
}

