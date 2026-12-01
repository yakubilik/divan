// What CallRecovery does with the troubles a call meets, for scripts/test-call-native.cjs. One line per check.
// The clockwork around it is VoiceEngine's: a watch every 0.4 s, notifications when an engine is started or
// stopped, and `working` as the engine reckons it (an engine just started is given its time).
func check(_ name: String, _ ok: Bool) { print((ok ? "ok " : "FAIL ") + name) }

struct Phone {
  /// Does the engine run, `t` seconds in, `since` seconds after its nth start?
  var runs: (_ t: Double, _ since: Double, _ start: Int) -> Bool = { _, _, _ in true }
  /// Is the microphone heard?
  var mic: (_ t: Double, _ since: Double, _ start: Int) -> Bool = { _, _, _ in true }
  /// A notification every so often, whatever the audio does.
  var noise: Double = .infinity
}

func run(_ p: Phone, _ seconds: Double) -> (restarts: Int, gaveUp: Double?, sameLast: Bool, gaveUpWorking: Bool) {
  var r = CallRecovery()
  var due: Double?, started = 0.0, last = -1.0, starts = 1, restarts = 0, nextLook = 1.0, nextNoise = p.noise, was = true
  var t = 0.0
  func trouble() { if case .check(let after) = r.trouble() { due = t + after } }
  while t < seconds {
    let up = p.runs(t, t - started, starts)
    if up, p.mic(t, t - started, starts) { last = t }
    let working = CallRecovery.working(running: up, lastFrame: last, started: started, now: t)
    if was, !up { trouble() }                     // a configuration change: the engine has stopped itself
    was = up
    if t >= nextNoise { nextNoise += p.noise; trouble() }
    if t >= nextLook {
      nextLook += 0.4
      r.look(heard: working && last > started, now: t)
      if !working { trouble() }
    }
    if let at = due, t >= at {
      due = nil
      switch r.due(working: working) {
      case .restart: restarts += 1; started = t; starts += 1; was = true
      case .giveUp: return (restarts, t, r.sameEngine, working)
      case .healthy: break
      }
    }
    t += 0.01
  }
  return (restarts, nil, r.sameEngine, false)
}

let storm = run(Phone(noise: 0.14), 20)
check("a configuration change every 140 ms while the audio works restarts nothing (\(storm.restarts))", storm.restarts == 0 && storm.gaveUp == nil)

let dead = run(Phone(runs: { _, _, _ in false }), 60)
check("an engine that never runs is started \(dead.restarts) times and given up on after \(dead.gaveUp ?? -1) s",
      dead.restarts == CallRecovery.limit && (dead.gaveUp ?? 99) < 12)

let deaf = run(Phone(mic: { t, _, _ in t < 3 }), 120)
check("an engine that runs and never delivers the microphone again is given up on too, after \(deaf.gaveUp ?? -1) s",
      deaf.gaveUp != nil && deaf.gaveUp! < 22 && deaf.restarts == CallRecovery.limit)

let fresh = run(Phone(mic: { _, _, _ in false }), 120)
check("and one that never delivered it at all, after \(fresh.gaveUp ?? -1) s", fresh.gaveUp != nil && fresh.gaveUp! < 22)

let born = run(Phone(runs: { _, since, n in n > 1 || since < 0.1 }), 20)
check("an engine stopped by its own making is started once (\(born.restarts))", born.restarts == 1 && born.gaveUp == nil)

// Stopped by every start until the last one allowed: the last look finds it working and says nothing.
let last = run(Phone(runs: { _, since, n in n > CallRecovery.limit || since < 0.1 }, noise: 0.5), 40)
check("working after the last restart allowed, with notifications still coming, is not given up on (\(last.restarts))",
      last.gaveUp == nil && last.restarts == CallRecovery.limit)
check("the last restart allowed starts the engine there is, not one that is yet to be stopped by its own making", CallRecovery.limit % 3 != 0)

let never = [storm, dead, deaf, fresh, born, last].contains { $0.gaveUpWorking }
check("nothing is given up on that is working", !never)

var far = CallRecovery()
var ok = true
for i in 0..<10 {
  let t = Double(i) * 20
  if case .check = far.trouble() {} else { ok = false }
  ok = far.due(working: false) == .restart && ok
  for k in 0..<20 { far.look(heard: true, now: t + 1 + Double(k) * 0.4) }
}
check("a route change now and then, all call long, is never given up on", ok)

var flap = CallRecovery()
var verdict = CallRecovery.Verdict.healthy
for i in 0..<20 where verdict != .giveUp {
  flap.look(heard: true, now: Double(i) * 2)         // heard for a moment between the stops, never for long
  flap.look(heard: true, now: Double(i) * 2 + 1)
  _ = flap.trouble()
  verdict = flap.due(working: false)
}
check("audio that comes back for a second at a time is given up on", verdict == .giveUp)

var call = CallRecovery()
call.interruption(began: true)
let during = call.trouble()
call.interruption(began: false)
let after = call.trouble()
check("nothing is tried while a phone call has the audio, and it is taken back after", during == .nothing && after != .nothing)

var late = CallRecovery()
_ = late.trouble()
late.interruption(began: true)
check("a check that comes due during an interruption restarts nothing", late.due(working: false) == .healthy)
