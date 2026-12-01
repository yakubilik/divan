// What CallRecovery does with the troubles a call meets, for scripts/test-call-native.cjs. One line per check.
func check(_ name: String, _ ok: Bool) { print((ok ? "ok " : "FAIL ") + name) }

/// Every `every` seconds, for `seconds`: an event, and the check it asked for when that is due.
func run(_ seconds: Double, every: Double, working: (Double) -> Bool) -> (restarts: Int, gaveUp: Double?) {
  var r = CallRecovery()
  var due: Double?
  var t = 0.0
  var next = 0.0
  while t < seconds {
    if let at = due, t >= at {
      due = nil
      _ = r.due(working: working(t), now: t)
    }
    if t >= next {
      next += every
      switch r.trouble(now: t) {
      case .check(let after): due = t + after
      case .giveUp: return (r.restarts, t)
      case .nothing: break
      }
    }
    t += 0.01
  }
  return (r.restarts, nil)
}

let storm = run(20, every: 0.14, working: { _ in true })
check("a configuration change every 140 ms while the audio works restarts nothing (\(storm.restarts))", storm.restarts == 0 && storm.gaveUp == nil)

let dead = run(60, every: 0.5, working: { _ in false })
check("audio that never comes back is restarted \(dead.restarts) times and then given up on after \(dead.gaveUp ?? -1) s",
      dead.restarts == CallRecovery.limit && (dead.gaveUp ?? 99) < 12)

var turns = CallRecovery()
var same: [Bool] = []
for _ in 0..<4 { _ = turns.trouble(now: 1); _ = turns.due(working: false, now: 1); same.append(turns.sameEngine) }
check("the engine there is, then a new one, then that one again: \(same)", same == [true, false, true, false])

let once = run(20, every: 0.5, working: { $0 > 0.2 })
check("one stop is one restart (\(once.restarts))", once.restarts <= 1 && once.gaveUp == nil)

var far = CallRecovery()
var ok = true
for i in 0..<10 {
  let t = Double(i) * 20
  if case .check = far.trouble(now: t) {} else { ok = false }
  ok = far.due(working: false, now: t + 0.1) == .restart && ok
}
check("a route change now and then, all call long, is never given up on", ok)

var call = CallRecovery()
call.interruption(began: true)
let during = call.trouble(now: 1)
call.interruption(began: false)
let after = call.trouble(now: 5)
check("nothing is tried while a phone call has the audio, and it is taken back after", during == .nothing && after != .nothing)

var late = CallRecovery()
_ = late.trouble(now: 1)
late.interruption(began: true)
check("a check that comes due during an interruption restarts nothing", late.due(working: false, now: 1.1) == .healthy)
