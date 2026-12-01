import AVFAudio
import Foundation

/// The audio of a streaming call: the microphone in, and everything the caller hears out, on one
/// `AVAudioEngine` with voice processing switched on.
///
/// One engine for both directions is the point. Voice processing is Apple's echo canceller, and it can only
/// take out what it knows is being played — so the reply goes through a player node on this same engine
/// rather than through another player, and the microphone that reaches JS is already echo-cancelled. That
/// is what lets the call listen while it talks (`src/voice-session.ts` does the rest: barge-in, turn ids).
///
/// **One owner for the audio session.** The ringback and the pickup click are played here too. They were
/// expo-audio's, and expo-audio switches the app's audio session off 0.1 s after a clip of its ends — which
/// is after the pickup, with this engine already running. Since iOS 8 that stops the running audio, and
/// since iOS 26 it does so without an error (AVAudioSession.h, `setActive`). Nothing but this file may
/// touch the session while a call is up; if something does anyway, the watch below takes the audio back.
///
/// **Never on the main thread.** Switching a session on and building a voice-processing engine take
/// hundreds of milliseconds on a phone. Everything here runs on `queue`, in the order it was asked for.
///
/// **What stops the audio is recovered from once.** See `CallRecovery`. A restart keeps what was queued:
/// the item that was playing goes on from where it was heard to, so a route change costs a gap and not the
/// answer.
///
/// Microphone audio leaves as 16 kHz mono PCM16 in 50 ms frames (`onMicFrame`), the format the daemon
/// takes. Playback arrives as PCM16 items of any rate; each reports `started` when it reaches the speaker
/// and `done` when it has been played, and `flush()` silences everything at once.
///
/// No Expo in here: `RacCallModule` hands it a function to send events with, so the file can be checked
/// on its own with `swiftc -typecheck`.
final class VoiceEngine {
  typealias Emit = (_ event: String, _ payload: [String: Any]) -> Void

  /// Something queued on the player. `from` is the frame it goes on from after a restart.
  private final class Item {
    let id: String
    let buffer: AVAudioPCMBuffer
    var from: AVAudioFramePosition = 0
    var announced = false
    /// When it last began to play on an engine that was running; nil while it does not.
    var since: Double?
    init(id: String, buffer: AVAudioPCMBuffer) { self.id = id; self.buffer = buffer }
    var left: AVAudioFrameCount { AVAudioFrameCount(max(0, AVAudioFramePosition(buffer.frameLength) - from)) }
  }

  private let emit: Emit
  private let queue = DispatchQueue(label: "rac.voice.engine", qos: .userInitiated)
  private let playFormat = AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 1)!

  // On `queue` from here on.
  private var engine: AVAudioEngine?
  private var player: AVAudioPlayerNode?
  private var observers: [NSObjectProtocol] = []
  private var engineObserver: NSObjectProtocol?
  private var watch: DispatchSourceTimer?
  private var recovery = CallRecovery()
  private var ownsSession = false
  private var callKit = false
  private var items: [Item] = []
  /// Bumped by everything that empties or replaces the player, so a completion from before it is ignored.
  private var generation = 0

  /// What JS asks for from its own thread, and what the microphone's thread writes.
  private let lock = NSLock()
  private var wanted = false
  private var running = false
  private var mic = MicFrames()
  private var counts = Counts()

  private struct Counts {
    var starts = 0, restarts = 0, config = 0, interruptions = 0, taken = 0, frames = 0, plays = 0, done = 0
    var buildMs = 0, gapMs = 0
    /// The last time the microphone was heard, and when the engine was last started: not the same thing.
    var lastFrame = 0.0, started = 0.0, voiceProcessing = false
    /// The causes of the restarts and how often each, by short names that are ours.
    var why: [(String, Int)] = []
    // The session as it was when the engine was last started. Read there and kept: asking the session
    // takes its time, and the report is asked for where the caller is waiting for silence.
    var rate = 0.0, volume: Float = 0, inputs = 0, out = "", mode = ""

    mutating func because(_ cause: String) {
      if let i = why.firstIndex(where: { $0.0 == cause }) { why[i].1 += 1 } else if why.count < 5 { why.append((cause, 1)) }
    }
  }

  init(emit: @escaping Emit) {
    self.emit = emit
  }

  deinit {
    watch?.cancel()
    for o in observers { NotificationCenter.default.removeObserver(o) }
    if let engineObserver { NotificationCenter.default.removeObserver(engineObserver) }
  }

  private static func nowMs() -> Double { Date().timeIntervalSince1970 * 1000 }
  private static func now() -> Double { ProcessInfo.processInfo.systemUptime }

  private func locked<T>(_ f: () -> T) -> T {
    lock.lock()
    defer { lock.unlock() }
    return f()
  }

  /// The call has its microphone and its player.
  var isRunning: Bool { locked { wanted && running } }

  // MARK: - starting and stopping

  /// Put the call's session in place and start the engine. `callKit` when the system activated the
  /// session for an answered call: then it is not ours to activate or to switch off. Asked of a call that
  /// is up, it only makes sure the audio is.
  func start(callKit: Bool, done: @escaping (Error?) -> Void) {
    queue.async {
      if self.locked({ self.wanted }) {
        if self.working() { return done(nil) }
        do {
          try self.build()
          // It could be had, so an interruption iOS never ended is over. Not before: in the middle of a
          // phone call it cannot be had, and its end is still to be waited for.
          if self.recovery.interrupted { self.interruptionOver() }
          done(nil)
        } catch {
          if self.recovery.interrupted { return done(Self.plain(error)) }
          self.trouble(Self.code(error))
          done(nil)
        }
        return
      }
      do {
        let session = AVAudioSession.sharedInstance()
        guard session.recordPermission == .granted else {
          throw NSError(domain: "RacVoice", code: 1, userInfo: [NSLocalizedDescriptionKey: "mic_denied"])
        }
        self.callKit = callKit
        self.recovery = CallRecovery()
        self.locked { self.counts = Counts(); self.wanted = true }
        self.observe()
        try self.build()
        self.startWatch()
        done(nil)
      } catch {
        self.end()
        done(Self.plain(error))
      }
    }
  }

  /// An error as a domain and a number. Its text is the system's, in the phone's language, and goes nowhere.
  private static func code(_ error: Error) -> String {
    let e = error as NSError
    return e.domain == "RacVoice" ? e.localizedDescription : "\(e.domain.suffix(16)) \(e.code)"
  }

  private static func plain(_ error: Error) -> Error {
    NSError(domain: "RacVoice", code: (error as NSError).code, userInfo: [NSLocalizedDescriptionKey: code(error)])
  }

  /// Let go of the microphone and the player. The session is switched off only if this engine switched
  /// it on (a call started in the app); CallKit's own session is CallKit's to end.
  func stop(done: (() -> Void)? = nil) {
    locked { wanted = false; running = false }
    queue.async {
      self.end()
      done?()
    }
  }

  private func end() {
    locked { wanted = false; running = false }
    watch?.cancel()
    watch = nil
    for o in observers { NotificationCenter.default.removeObserver(o) }
    observers = []
    generation += 1
    items = []
    drop()
    if ownsSession {
      try? AVAudioSession.sharedInstance().setActive(false, options: [.notifyOthersOnDeactivation])
      ownsSession = false
    }
  }

  /// The engine goes; what was queued on it stays in `items`.
  private func drop() {
    locked { running = false }
    generation += 1
    if let engineObserver { NotificationCenter.default.removeObserver(engineObserver) }
    engineObserver = nil
    guard let engine else { return }
    player?.stop()
    engine.inputNode.removeTap(onBus: 0)
    engine.stop()
    self.engine = nil
    player = nil
  }

  /// The session as a call needs it, switched on.
  private func takeSession() throws {
    let session = AVAudioSession.sharedInstance()
    try session.setCategory(.playAndRecord, mode: .voiceChat, options: [.allowBluetoothHFP, .defaultToSpeaker])
    try? session.setPreferredSampleRate(48000)
    try? session.setPreferredIOBufferDuration(0.01)
    if !callKit {
      try session.setActive(true, options: [])
      ownsSession = true
    }
  }

  /// A new engine on the session as it is now, with whatever is queued put back on its player.
  private func build() throws {
    let t0 = Self.now()
    markHeard()
    drop()
    try takeSession()
    let engine = AVAudioEngine()
    let input = engine.inputNode
    // The echo canceller. It also turns on Apple's noise suppression and automatic gain on the input.
    try input.setVoiceProcessingEnabled(true)
    if #available(iOS 17.0, *) {
      // Voice processing ducks every other sound the app plays; the reply is on this engine, so nothing
      // else needs ducking and the reply must not be turned down.
      input.voiceProcessingOtherAudioDuckingConfiguration =
        AVAudioVoiceProcessingOtherAudioDuckingConfiguration(enableAdvancedDucking: false, duckingLevel: .min)
    }
    let player = AVAudioPlayerNode()
    engine.attach(player)
    engine.connect(player, to: engine.mainMixerNode, format: playFormat)
    self.engine = engine
    self.player = player
    // Handed to the queue and not acted on in the notification: it is posted from a queue of the engine's
    // own, and an engine let go of in there deadlocks (AVAudioEngine.h).
    engineObserver = NotificationCenter.default.addObserver(
      forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil) { [weak self] _ in
      self?.queue.async {
        guard let self else { return }
        self.locked { self.counts.config += 1 }
        self.trouble("config")
      }
    }
    do { try run() } catch { drop(); throw error }
    let ms = Int((Self.now() - t0) * 1000)
    locked {
      counts.starts += 1
      counts.buildMs = max(counts.buildMs, ms)
      counts.voiceProcessing = input.isVoiceProcessingEnabled
    }
  }

  /// Start the engine there is (again), and put what is queued on its player. A configuration change stops
  /// an engine and leaves it whole; starting it again is the whole repair. It must not be replaced for
  /// one: switching voice processing on changes the hardware's format, which is itself a configuration
  /// change, so a new engine is stopped by its own making, and so is the next one, for as long as it is
  /// answered with another (120 engines in 19 s on iOS 27.2, with nothing played and nothing heard).
  private func run() throws {
    guard let engine, let player else { return }
    generation += 1
    locked { running = false }
    player.stop()
    engine.inputNode.removeTap(onBus: 0)
    let format = engine.inputNode.outputFormat(forBus: 0)
    guard format.sampleRate > 0, format.channelCount > 0 else {
      throw NSError(domain: "RacVoice", code: 2, userInfo: [NSLocalizedDescriptionKey: "no microphone input"])
    }
    // No format named: the tap hands over whatever the node has, and `MicFrames` follows it.
    engine.inputNode.installTap(onBus: 0, bufferSize: AVAudioFrameCount(format.sampleRate / 50), format: nil) { [weak self] buffer, _ in
      self?.capture(buffer)
    }
    engine.prepare()
    try engine.start()
    player.play()
    let session = AVAudioSession.sharedInstance()
    let seen = (session.sampleRate, session.outputVolume, session.inputNumberOfChannels, Self.output(), session.mode.rawValue)
    locked {
      running = true
      mic = MicFrames()
      counts.started = Self.now()
      (counts.rate, counts.volume, counts.inputs, counts.out, counts.mode) = seen
    }
    for item in items { schedule(item) }
    announce()
  }

  // MARK: - the audio stopping under the call

  /// Audio is moving: the engine runs and the microphone is being heard. Nothing else is asked of it: a new
  /// hardware format stops the engine by itself, and one that did not is followed by `MicFrames`.
  private func working() -> Bool {
    let (last, started) = locked { (counts.lastFrame, counts.started) }
    return CallRecovery.working(running: engine?.isRunning == true, lastFrame: last, started: started, now: Self.now())
  }

  /// `why` is a short name of ours: it ends up in a log.
  private func trouble(_ why: String) {
    guard locked({ wanted }) else { return }
    guard case .check(let after) = recovery.trouble() else { return }
    queue.asyncAfter(deadline: .now() + after) { [weak self] in self?.check(why) }
  }

  private func check(_ why: String) {
    guard locked({ wanted }), recovery.pending else { return }
    switch recovery.due(working: working()) {
    case .healthy:
      return
    case .giveUp:
      return fail(why)
    case .restart:
      break
    }
    locked {
      counts.restarts += 1
      counts.because(why)
    }
    do {
      // The same engine first; another one only when that did not bring the audio back.
      if engine != nil, recovery.sameEngine {
        markHeard()
        try takeSession()
        try run()
      } else {
        try build()
      }
      emit("onAudioRoute", ["reason": "rebuilt", "flushed": false, "output": Self.output()])
    } catch {
      trouble(Self.code(error))
    }
  }

  private func fail(_ why: String) {
    end()
    emit("onAudioFailed", ["reason": why])
  }

  /// Nobody says when another part of the app switches the session off, so the microphone is the witness:
  /// a frame every 50 ms, or something has stopped it.
  private func startWatch() {
    let t = DispatchSource.makeTimerSource(queue: queue)
    t.schedule(deadline: .now() + 1, repeating: 0.4)
    t.setEventHandler { [weak self] in
      guard let self, !self.recovery.interrupted else { return }
      let working = self.working()
      let heard = self.locked { self.counts.lastFrame > self.counts.started }
      self.recovery.look(heard: working && heard, now: Self.now())
      if working { return }
      self.locked { self.counts.taken += 1 }
      self.trouble(self.engine?.isRunning == true ? "nomic" : "stopped")
    }
    t.resume()
    watch = t
  }

  /// The kind of output, never its name: a headset is often called after the person it belongs to.
  private static func output() -> String {
    AVAudioSession.sharedInstance().currentRoute.outputs.first?.portType.rawValue ?? ""
  }

  private func observe() {
    let center = NotificationCenter.default
    let session = AVAudioSession.sharedInstance()
    observers.append(center.addObserver(forName: AVAudioSession.routeChangeNotification, object: session, queue: nil) { [weak self] note in
      let raw = (note.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt) ?? 0
      let name: String
      switch AVAudioSession.RouteChangeReason(rawValue: raw) {
      case .newDeviceAvailable: name = "newDeviceAvailable"
      case .oldDeviceUnavailable: name = "oldDeviceUnavailable"
      case .override: name = "override"
      case .categoryChange: name = "categoryChange"
      default: name = "other"
      }
      self?.queue.async {
        guard let self, self.locked({ self.wanted }) else { return }
        self.emit("onAudioRoute", ["reason": name, "output": Self.output()])
        self.trouble("route")
      }
    })
    observers.append(center.addObserver(forName: AVAudioSession.interruptionNotification, object: session, queue: nil) { [weak self] note in
      let raw = (note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt) ?? 0
      let began = AVAudioSession.InterruptionType(rawValue: raw) == .began
      self?.queue.async { self?.interruption(began: began) }
    })
    observers.append(center.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: session, queue: nil) { [weak self] _ in
      self?.queue.async {
        guard let self else { return }
        // Every audio object is dead, whatever it says of itself.
        self.markHeard()
        self.drop()
        self.trouble("reset")
      }
    })
  }

  /// A phone call or Siri. The audio is let go of and the observers are kept: they are how the end of it
  /// is heard.
  private func interruption(began: Bool) {
    guard locked({ wanted }) else { return }
    if began {
      recovery.interruption(began: true)
      locked { counts.interruptions += 1 }
      items = []
      drop()
      emit("onAudioInterruption", ["began": true])
    } else if recovery.interrupted {
      interruptionOver()
      trouble("interrupt")
    }
  }

  private func interruptionOver() {
    recovery.interruption(began: false)
    emit("onAudioInterruption", ["began": false])
  }

  // MARK: - microphone

  private func capture(_ buffer: AVAudioPCMBuffer) {
    let at = Self.nowMs()
    let up = Self.now()
    let frames: [Data] = locked {
      if !wanted { return [] }
      if counts.lastFrame > counts.started { counts.gapMs = max(counts.gapMs, Int((up - counts.lastFrame) * 1000)) }
      counts.lastFrame = up
      let out = mic.take(buffer)
      counts.frames += out.count
      return out
    }
    // Each frame is stamped with when its first sample was heard.
    for (i, f) in frames.enumerated() {
      emit("onMicFrame", ["pcm": f.base64EncodedString(), "t_ms": at - Double(frames.count - i) * 50.0])
    }
  }

  // MARK: - playback

  /// Queue PCM16 mono at `rate` as item `id`.
  func play(id: String, pcm: Data, rate: Double) {
    queue.async {
      guard self.locked({ self.wanted }), let buffer = self.floats(pcm, rate) else { return }
      self.locked { self.counts.plays += 1 }
      let item = Item(id: id, buffer: buffer)
      self.items.append(item)
      if self.player != nil { self.schedule(item) }
      self.announce()
    }
  }

  private func floats(_ pcm: Data, _ rate: Double) -> AVAudioPCMBuffer? {
    let count = pcm.count / 2
    guard count > 0,
          let src = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: rate, channels: 1, interleaved: true),
          let inBuf = AVAudioPCMBuffer(pcmFormat: src, frameCapacity: AVAudioFrameCount(count)) else { return nil }
    inBuf.frameLength = AVAudioFrameCount(count)
    pcm.withUnsafeBytes { raw in
      if let base = raw.baseAddress { memcpy(inBuf.int16ChannelData![0], base, count * 2) }
    }
    guard let conv = AVAudioConverter(from: src, to: playFormat) else { return nil }
    let cap = AVAudioFrameCount(Double(count) * playFormat.sampleRate / rate) + 64
    guard let outBuf = AVAudioPCMBuffer(pcmFormat: playFormat, frameCapacity: cap) else { return nil }
    var fed = false
    var error: NSError?
    conv.convert(to: outBuf, error: &error) { _, status in
      if fed { status.pointee = .endOfStream; return nil }
      fed = true
      status.pointee = .haveData
      return inBuf
    }
    return error == nil && outBuf.frameLength > 0 ? outBuf : nil
  }

  private func schedule(_ item: Item) {
    guard let player else { return }
    let gen = generation
    guard let buffer = item.from == 0 ? item.buffer : Self.tail(item) else {
      // Heard to its end before the engine was started again.
      queue.async { self.finished(item, gen) }
      return
    }
    player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self] _ in
      self?.queue.async { self?.finished(item, gen) }
    }
  }

  private static func tail(_ item: Item) -> AVAudioPCMBuffer? {
    guard item.left > 0, let out = AVAudioPCMBuffer(pcmFormat: item.buffer.format, frameCapacity: item.left),
          let from = item.buffer.floatChannelData, let to = out.floatChannelData else { return nil }
    out.frameLength = item.left
    memcpy(to[0], from[0] + Int(item.from), Int(item.left) * MemoryLayout<Float>.size)
    return out
  }

  /// The head of the queue is the one that is playing: say so, once.
  private func announce() {
    guard let head = items.first, engine?.isRunning == true else { return }
    if head.since == nil { head.since = Self.now() }
    if head.announced { return }
    head.announced = true
    let latency = AVAudioSession.sharedInstance().outputLatency * 1000
    emit("onPlayback", ["id": head.id, "state": "started", "t_ms": Self.nowMs() + latency])
  }

  /// Before an engine is started again or replaced: how far into the item that was playing the caller got.
  /// Measured up to the last time the microphone was heard, which is the last time this audio is known to
  /// have been moving: an engine that was started and never heard from has played nothing.
  private func markHeard() {
    guard let head = items.first, let since = head.since else { return }
    head.since = nil
    let heard = max(0, min(Self.now(), locked { counts.lastFrame }) - since)
    head.from = min(AVAudioFramePosition(head.buffer.frameLength), head.from + AVAudioFramePosition(heard * playFormat.sampleRate))
  }

  /// The player is done with a buffer. An engine that stops says this of everything queued on it, played or
  /// not, so it is only believed of one that is running; what is left is put back when it starts again.
  private func finished(_ item: Item, _ gen: Int) {
    guard gen == generation, engine?.isRunning == true, items.first === item else { return }
    items.removeFirst()
    locked { counts.done += 1 }
    emit("onPlayback", ["id": item.id, "state": "done", "t_ms": Self.nowMs()])
    announce()
  }

  /// Silence now and drop everything queued. The player is ready for the next item straight after.
  func flush() {
    queue.async {
      self.generation += 1
      self.items = []
      self.player?.stop()
      if self.engine?.isRunning == true { self.player?.play() }
    }
  }

  // MARK: - the system voice, through this engine

  private var synth: AVSpeechSynthesizer?

  /// The system voice's audio for `text`, as PCM16 mono, for `play`. Synthesised rather than spoken, so a
  /// call that has to use it still goes through the echo canceller and still reports what was heard.
  func synthesize(text: String, language: String, voice: String?, rate: Float,
                  done: @escaping (_ pcm: Data, _ rate: Double) -> Void) {
    let utterance = AVSpeechUtterance(string: text)
    utterance.voice = voice.flatMap { AVSpeechSynthesisVoice(identifier: $0) } ?? AVSpeechSynthesisVoice(language: language)
    utterance.rate = AVSpeechUtteranceDefaultSpeechRate * rate
    let synth = AVSpeechSynthesizer()
    self.synth = synth
    var out = Data()
    var sampleRate = 22050.0
    var finished = false
    synth.write(utterance) { buffer in
      guard !finished else { return }
      guard let pcm = buffer as? AVAudioPCMBuffer else { return }
      if pcm.frameLength == 0 {
        finished = true
        done(out, sampleRate)
        return
      }
      sampleRate = pcm.format.sampleRate
      let n = Int(pcm.frameLength)
      if let i16 = pcm.int16ChannelData {
        out.append(Data(bytes: i16[0], count: n * 2))
      } else if let f32 = pcm.floatChannelData {
        var s = [Int16](repeating: 0, count: n)
        for k in 0..<n { s[k] = Int16(max(-1, min(1, f32[0][k])) * 32767) }
        s.withUnsafeBufferPointer { out.append(Data(buffer: $0)) }
      }
    }
  }

  // MARK: - what happened, for the call's report

  /// Counters of this call, for the line the phone leaves in the daemon's log (docs/voice-phone.md).
  func report() -> [String: Any] {
    let c = locked { counts }
    return [
      "starts": c.starts, "restarts": c.restarts, "why": c.why.map { "\($0.0)*\($0.1)" }.joined(separator: ","),
      "config": c.config, "intr": c.interruptions, "taken": c.taken, "build_ms": c.buildMs,
      "frames": c.frames, "gap_ms": c.gapMs, "plays": c.plays, "done": c.done,
      "vp": c.voiceProcessing, "rate": Int(c.rate), "in": c.inputs, "out": c.out, "mode": c.mode.replacingOccurrences(of: "AVAudioSessionMode", with: ""),
      "vol": Int((c.volume * 100).rounded()),
    ]
  }
}

/// Whatever the microphone's tap hands over, as 50 ms frames of 16 kHz mono PCM16.
///
/// The first channel only. With voice processing on, the input can come with several channels of which one
/// is the processed microphone, and a converter asked to mix an unknown layout of them down may answer with
/// silence.
struct MicFrames {
  private let out = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
  private let frame = 800
  private var converter: AVAudioConverter?
  private var pending: [Int16] = []

  mutating func take(_ buffer: AVAudioPCMBuffer) -> [Data] {
    guard let mono = Self.first(buffer) else { return [] }
    if converter?.inputFormat != mono.format { converter = AVAudioConverter(from: mono.format, to: out) }
    guard let converter else { return [] }
    let capacity = AVAudioFrameCount(Double(mono.frameLength) * out.sampleRate / mono.format.sampleRate) + 32
    guard let made = AVAudioPCMBuffer(pcmFormat: out, frameCapacity: capacity) else { return [] }
    var fed = false
    var error: NSError?
    converter.convert(to: made, error: &error) { _, status in
      if fed { status.pointee = .noDataNow; return nil }
      fed = true
      status.pointee = .haveData
      return mono
    }
    guard error == nil, let ch = made.int16ChannelData, made.frameLength > 0 else { return [] }
    pending.append(contentsOf: UnsafeBufferPointer(start: ch[0], count: Int(made.frameLength)))
    var frames: [Data] = []
    while pending.count >= frame {
      frames.append(pending[0..<frame].withUnsafeBufferPointer { Data(buffer: $0) })
      pending.removeFirst(frame)
    }
    return frames
  }

  static func first(_ buffer: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
    let n = Int(buffer.frameLength)
    guard n > 0, buffer.format.sampleRate > 0,
          let format = AVAudioFormat(standardFormatWithSampleRate: buffer.format.sampleRate, channels: 1),
          let mono = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: buffer.frameLength),
          let to = mono.floatChannelData?[0] else { return nil }
    mono.frameLength = buffer.frameLength
    let step = buffer.stride
    if let f = buffer.floatChannelData {
      for i in 0..<n { to[i] = f[0][i * step] }
    } else if let s = buffer.int16ChannelData {
      for i in 0..<n { to[i] = Float(s[0][i * step]) / 32768 }
    } else {
      return nil
    }
    return mono
  }
}
