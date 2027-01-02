import AVFoundation
import AudioToolbox
import Foundation
import os

/// One call, from the phone's side (docs/TALK.md, docs/PROTOCOL.md).
///
/// Microphone -> echo canceller -> 16 kHz -> Opus, 20 ms a frame -> WebSocket,
/// and back: WebSocket -> Opus -> a playout buffer per utterance -> speaker.
/// Nothing here runs on the JavaScript thread; the screen is told the phase,
/// the captions and the numbers, and draws them when it can.
///
/// The numbers are the point of the last third of this file: for every answer
/// the phone knows when the caller's last word left the microphone (the daemon
/// names it on the phone's own capture clock) and when the first sample of the
/// answer reached the speaker, and it keeps the difference.

private let upRate = 16000.0
private let downRate = 24000.0
private let frameMs = 20
private let minPrebufferMs = 40
private let maxPrebufferMs = 250
private let log = Logger(subsystem: "dev.divan.talk", category: "call")

// MARK: - Opus, through the system's codec

/// The system has had an Opus codec since iOS 11. If it will not make a
/// converter for these formats the call falls back to PCM, which both ends
/// always speak.
final class OpusPair {
  private let pcmIn: AVAudioFormat
  private let pcmOut: AVAudioFormat
  private let opusUp: AVAudioFormat
  private let opusDown: AVAudioFormat
  private let enc: AVAudioConverter
  private let dec: AVAudioConverter

  init?() {
    func opus(_ rate: Double) -> AVAudioFormat? {
      var d = AudioStreamBasicDescription(
        mSampleRate: rate, mFormatID: kAudioFormatOpus, mFormatFlags: 0, mBytesPerPacket: 0,
        mFramesPerPacket: UInt32(rate) * UInt32(frameMs) / 1000, mBytesPerFrame: 0, mChannelsPerFrame: 1,
        mBitsPerChannel: 0, mReserved: 0)
      return AVAudioFormat(streamDescription: &d)
    }
    guard let i = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: upRate, channels: 1, interleaved: true),
          let o = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: downRate, channels: 1, interleaved: false),
          let up = opus(upRate), let down = opus(downRate),
          let e = AVAudioConverter(from: i, to: up), let d = AVAudioConverter(from: down, to: o)
    else { return nil }
    e.bitRate = 28000
    pcmIn = i; pcmOut = o; opusUp = up; opusDown = down; enc = e; dec = d
  }

  /// One 20 ms frame of int16 in, one packet out.
  func encode(_ frame: [Int16]) -> Data? {
    guard let inBuf = AVAudioPCMBuffer(pcmFormat: pcmIn, frameCapacity: AVAudioFrameCount(frame.count)) else { return nil }
    inBuf.frameLength = AVAudioFrameCount(frame.count)
    frame.withUnsafeBufferPointer { src in
      inBuf.int16ChannelData![0].update(from: src.baseAddress!, count: frame.count)
    }
    let out = AVAudioCompressedBuffer(format: opusUp, packetCapacity: 1,
                                      maximumPacketSize: max(1500, enc.maximumOutputPacketSize))
    var given = false
    var err: NSError?
    let status = enc.convert(to: out, error: &err) { _, outStatus in
      if given { outStatus.pointee = .noDataNow; return nil }
      given = true
      outStatus.pointee = .haveData
      return inBuf
    }
    guard err == nil, status != .error, out.byteLength > 0 else { return nil }
    return Data(bytes: out.data, count: Int(out.byteLength))
  }

  /// One packet in, 20 ms of float out.
  func decode(_ packet: Data) -> [Float]? {
    let inBuf = AVAudioCompressedBuffer(format: opusDown, packetCapacity: 1, maximumPacketSize: max(1500, packet.count))
    packet.withUnsafeBytes { raw in
      inBuf.data.copyMemory(from: raw.baseAddress!, byteCount: packet.count)
    }
    inBuf.byteLength = UInt32(packet.count)
    inBuf.packetCount = 1
    inBuf.packetDescriptions?.pointee = AudioStreamPacketDescription(
      mStartOffset: 0, mVariableFramesInPacket: 0, mDataByteSize: UInt32(packet.count))
    let frames = AVAudioFrameCount(downRate) * AVAudioFrameCount(frameMs) / 1000
    guard let out = AVAudioPCMBuffer(pcmFormat: pcmOut, frameCapacity: frames * 2) else { return nil }
    var given = false
    var err: NSError?
    let status = dec.convert(to: out, error: &err) { _, outStatus in
      if given { outStatus.pointee = .noDataNow; return nil }
      given = true
      outStatus.pointee = .haveData
      return inBuf
    }
    guard err == nil, status != .error, out.frameLength > 0 else { return nil }
    return Array(UnsafeBufferPointer(start: out.floatChannelData![0], count: Int(out.frameLength)))
  }
}

// MARK: - What is waiting to be played

/// Audio by utterance, read by the audio thread. An utterance starts once
/// enough of it is here (or all of it), can be held while the computer works
/// out whether the caller interrupted, and can be thrown away.
///
/// "Enough" is 40 ms on a steady line and grows with the line's jitter, up to
/// 250 ms: the computer sends speech about four times faster than it is
/// spoken, so what has to be covered is only the unevenness of the first few
/// packets. Measured through an emulated 240 ms, 5 % loss path, a fixed 40 ms
/// left 1.4 s of gaps in eleven answers. An utterance that does run dry waits
/// for the same amount again instead of playing a packet at a time.
final class Playout {
  private struct Utt {
    let id: Int
    var samples: [Float] = []
    var read = 0
    var ended = false
    var started = false
    var dry = false            // ran out mid-sentence: wait for a buffer's worth again
  }
  struct Report {
    var first: [(utt: Int, at: TimeInterval)] = []
    var played: [Int] = []
    var underrunSamples = 0
    var peak: Float = 0
  }

  private var lock = os_unfair_lock()
  private var queue: [Utt] = []
  private var held = false
  private var report = Report()
  private var prebufferSamples = Int(downRate) * minPrebufferMs / 1000
  /// Utterances thrown away because the caller spoke over them. The computer
  /// counts a read-back as heard only when the phone says it played to its
  /// end, so one that was dropped must never be reported as played.
  private var dropped = Set<Int>()

  func setPrebuffer(ms: Int) {
    os_unfair_lock_lock(&lock)
    prebufferSamples = Int(downRate) * max(minPrebufferMs, min(maxPrebufferMs, ms)) / 1000
    os_unfair_lock_unlock(&lock)
  }

  func append(_ utt: Int, _ samples: [Float]) {
    os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
    guard !dropped.contains(utt), !samples.isEmpty else { return }
    if let i = queue.firstIndex(where: { $0.id == utt }) {
      queue[i].samples.append(contentsOf: samples)
    } else {
      queue.append(Utt(id: utt, samples: samples))
    }
  }

  func end(_ utt: Int) {
    os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
    if let i = queue.firstIndex(where: { $0.id == utt }) {
      queue[i].ended = true
    } else if !dropped.contains(utt) {
      // Nothing of it ever arrived, and it was not thrown away: it is over.
      report.played.append(utt)
    }
  }

  /// Drop everything up to and including `utt`.
  func flush(_ utt: Int) {
    os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
    dropped.insert(utt)
    if let i = queue.firstIndex(where: { $0.id == utt }) {
      for u in queue[0...i] { dropped.insert(u.id) }
      queue.removeSubrange(0...i)
    } else {
      for u in queue { dropped.insert(u.id) }
      queue.removeAll()
    }
    if dropped.count > 256 { dropped = [utt] }
    held = false
  }

  func hold(_ on: Bool) {
    os_unfair_lock_lock(&lock); held = on; os_unfair_lock_unlock(&lock)
  }

  /// After a reconnect, any utterance still waiting for its end will not get
  /// what was skipped while the socket was gone: play out what arrived without
  /// reporting it as heard whole, and release any hold.
  func resumed() {
    os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
    held = false
    for i in queue.indices where !queue[i].ended {
      dropped.insert(queue[i].id)
      queue[i].ended = true
    }
    if dropped.count > 256 { dropped = Set(queue.map(\.id)) }
  }

  func reset() {
    os_unfair_lock_lock(&lock); queue.removeAll(); held = false; os_unfair_lock_unlock(&lock)
  }

  var speaking: Bool {
    os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
    return !queue.isEmpty && queue[0].started
  }

  func take() -> Report {
    os_unfair_lock_lock(&lock); defer { os_unfair_lock_unlock(&lock) }
    let r = report
    report = Report()
    return r
  }

  /// The audio thread. Fills `out` with `count` samples.
  func render(_ out: UnsafeMutablePointer<Float>, _ count: Int, now: TimeInterval) {
    var done = 0
    os_unfair_lock_lock(&lock)
    while done < count, !held, !queue.isEmpty {
      let left = queue[0].samples.count - queue[0].read
      if !queue[0].started {
        if left < prebufferSamples && !queue[0].ended { break }
        queue[0].started = true
        report.first.append((queue[0].id, now + Double(done) / downRate))
      }
      if queue[0].dry {
        if left < prebufferSamples && !queue[0].ended {
          report.underrunSamples += count - done
          break
        }
        queue[0].dry = false
      }
      if left == 0 {
        if queue[0].ended {
          if !dropped.contains(queue[0].id) {
            report.played.append(queue[0].id)
          }
          queue.removeFirst()
          continue
        }
        queue[0].dry = true
        report.underrunSamples += count - done      // mid-sentence and nothing to play
        break
      }
      let n = min(left, count - done)
      queue[0].samples.withUnsafeBufferPointer { src in
        (out + done).update(from: src.baseAddress! + queue[0].read, count: n)
      }
      queue[0].read += n
      done += n
    }
    var peak: Float = 0
    for i in stride(from: 0, to: done, by: 8) { peak = max(peak, abs(out[i])) }
    if peak > report.peak { report.peak = peak }
    os_unfair_lock_unlock(&lock)
    if done < count {
      (out + done).update(repeating: 0, count: count - done)
    }
  }
}

// MARK: - Dictation's start and stop sounds

/// The two sounds dictation makes: Claude Desktop's own cues for its voice
/// input, the start one as the microphone opens and the stop one as it
/// closes. They are decoded once, ahead of the first tap (`load`), and played
/// through the line's own audio graph, so the echo canceller takes them out
/// of what the microphone hears and they never come back as words.
enum Cues {
  private static let lock = NSLock()
  private static var buffers: [String: AVAudioPCMBuffer] = [:]
  private static let loader = DispatchQueue(label: "dev.divan.talk.cues", qos: .utility)

  /// `start` and `stop` are what the JavaScript bundle resolved the sound
  /// files to: a file in the app, or the development server's URL.
  static func load(start: String, stop: String) {
    loader.async {
      for (name, where_) in [("start", start), ("stop", stop)] {
        if let b = decode(where_) {
          lock.lock(); buffers[name] = b; lock.unlock()
        } else {
          log.error("cue \(name, privacy: .public) could not be read from \(where_, privacy: .public)")
        }
      }
    }
  }

  /// The part of `b` from frame `offset` on.
  static func tail(_ b: AVAudioPCMBuffer, from offset: AVAudioFramePosition) -> AVAudioPCMBuffer? {
    let n = AVAudioFrameCount(max(0, AVAudioFramePosition(b.frameLength) - offset))
    guard n > 0, let src = b.floatChannelData,
          let out = AVAudioPCMBuffer(pcmFormat: b.format, frameCapacity: n), let dst = out.floatChannelData else { return nil }
    out.frameLength = n
    let stride = b.stride
    for ch in 0..<Int(b.format.channelCount) {
      if b.format.isInterleaved {
        dst[0].update(from: src[0] + Int(offset) * stride, count: Int(n) * stride)
        break
      }
      dst[ch].update(from: src[ch] + Int(offset), count: Int(n))
    }
    return out
  }

  static func buffer(_ name: String) -> AVAudioPCMBuffer? {
    lock.lock(); defer { lock.unlock() }
    return buffers[name]
  }

  private static func decode(_ where_: String) -> AVAudioPCMBuffer? {
    guard let url = where_.hasPrefix("/") ? URL(fileURLWithPath: where_) : URL(string: where_) else { return nil }
    var fileURL = url
    if !url.isFileURL {
      // The development server: fetched once into this app's own temporary folder.
      guard let data = try? Data(contentsOf: url) else { return nil }
      fileURL = FileManager.default.temporaryDirectory.appendingPathComponent("divan-cue-\(abs(where_.hashValue)).mp3")
      guard (try? data.write(to: fileURL)) != nil else { return nil }
    }
    guard let file = try? AVAudioFile(forReading: fileURL),
          let buf = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: AVAudioFrameCount(file.length)),
          (try? file.read(into: buf)) != nil else { return nil }
    return buf
  }
}

// MARK: - The call

final class TalkLine: NSObject, URLSessionWebSocketDelegate {
  struct Options {
    var url: String
    var kind: String
    var chatId: String?
    var lang: String
    var audioFile: String?
    /// "call", or "dictate": words back into the text box and nothing said
    /// (docs/PROTOCOL.md, "Dictation").
    var mode: String = "call"
    var muted: Bool = false
    var speaker: Bool = true
    var headless: Bool = false
  }

  /// The latest voice levels, 0-1, of whichever line is up: the caller's
  /// and the computer's. The call screen's ring reads them every frame
  /// (`TalkRingView`), so its motion does not wait on JavaScript.
  /// Written on the line's queue, read on the main thread: behind a lock.
  static var level: (mic: Double, out: Double) {
    get { levelLock.lock(); defer { levelLock.unlock() }; return _level }
    set { levelLock.lock(); _level = newValue; levelLock.unlock() }
  }
  private static var _level: (mic: Double, out: Double) = (0, 0)
  private static let levelLock = NSLock()

  /// Which call this is. Every event carries it: a line that is ending while
  /// the next one starts must not be taken for the next one.
  let id: Int
  private let emitRaw: ([String: Any]) -> Void
  private var opt: Options
  /// False once another line has taken over the audio session: this one then
  /// ends without switching the session off under its successor.
  private var ownsSession = true
  private let q = DispatchQueue(label: "dev.divan.talk", qos: .userInteractive)
  private let engine = AVAudioEngine()
  private var sink: AVAudioSinkNode?
  private var source: AVAudioSourceNode?
  let playout = Playout()
  private var opus: OpusPair?
  private var codec = "pcm16"
  private var resampler: AVAudioConverter?
  private var hwFormat: AVAudioFormat?
  private var session: URLSession!
  private var task: URLSessionWebSocketTask?
  private var timer: DispatchSourceTimer?
  private var fileTimer: DispatchSourceTimer?

  private var callId: String?
  private var phase = "connecting"
  private var remotePhase = "listening"
  private(set) var ended = false
  private var muted = false
  private var speaker = true
  private var ready = false
  private var seq: UInt32 = 0
  private var pcm: [Int16] = []                 // captured, not yet a whole frame
  private var captured = 0                      // samples at 16 kHz since the call began
  private var clockZero: TimeInterval = 0       // uptime at capture sample 0
  private var eosByUtt: [Int: Int] = [:]
  private var latencies: [Int] = []
  private var underrunSamples = 0
  private var reconnects = 0
  private var retryAt: TimeInterval = 0
  private var lostAt: TimeInterval = 0
  private var began = ProcessInfo.processInfo.systemUptime
  private var dialledAt: TimeInterval = 0
  private var heardAt: TimeInterval = 0         // the last time anything came from the computer
  private var tickedAt: TimeInterval = 0
  private var loading = false                   // the computer said it is loading its models
  private var pingN = 0
  private var pingAt: [Int: TimeInterval] = [:]
  private var rttMs: Int?
  private var rtts: [Int] = []                  // the last few round trips: their spread is the jitter
  private var bumpMs = 0                        // added after running dry, taken back slowly
  private var micPeak: Float = 0
  private var ticks = 0
  private var fileSamples: [Int16] = []
  private var filePos = 0
  // Dictation.
  private var dictating: Bool { opt.mode == "dictate" }
  private var cuePlayer: AVAudioPlayerNode?
  /// What the microphone heard and is not in the box for good yet: a person
  /// starts talking at the start sound, not when the socket is up, and goes
  /// on talking when it breaks.
  private var keep = DictationKeep()
  private var ending = false
  private var endBy: TimeInterval = 0           // when the last words are no longer waited for
  private var stopBy: TimeInterval = 0          // …however the line does: one that always breaks at the same place ends
  private var leaving = false                   // the app left the front: that time is not put off again
  private var doneSeen = false
  private var pendingCue: String?
  /// The cue playing: its name, when it was asked for, when this part of it
  /// started and from which frame. Read when the graph is rebuilt under it.
  private var cue: (name: String, asked: TimeInterval, at: TimeInterval, offset: AVAudioFramePosition)?
  private var cueGen = 0
  private var endCueUntil: TimeInterval = 0
  private var listenedAt: TimeInterval = 0

  init(id: Int, options: Options, emit: @escaping ([String: Any]) -> Void) {
    self.id = id
    self.opt = options
    self.muted = options.mode == "dictate" ? false : options.muted
    self.speaker = options.speaker
    self.emitRaw = emit
    super.init()
    session = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: nil)
  }

  var isMuted: Bool { q.sync { muted } }
  var isSpeakerOn: Bool { q.sync { speaker } }

  // MARK: life

  func start() {
    q.async {
      self.opus = self.opt.headless ? nil : OpusPair()
      self.codec = self.opus != nil ? "opus" : "pcm16"
      if !self.opt.headless {
        do {
          try self.startAudio()
        } catch {
          self.finish("audio", "\(error.localizedDescription)")
          return
        }
      }
      if self.dictating {
        // The microphone is open: the start sound now, not when the socket is.
        self.listenedAt = ProcessInfo.processInfo.systemUptime
        self.playCue("start")
        let ms = Int((self.listenedAt - self.began) * 1000)
        log.notice("dictation listening \(ms) ms after the tap")
        self.emit(["type": "listening", "ms": ms])
      }
      self.setPhase("connecting")
      self.dial()
      let t = DispatchSource.makeTimerSource(queue: self.q)
      t.schedule(deadline: .now() + .milliseconds(20), repeating: .milliseconds(20), leeway: .milliseconds(2))
      t.setEventHandler { [weak self] in self?.tick() }
      t.resume()
      self.timer = t
      #if os(iOS)
      NotificationCenter.default.addObserver(self, selector: #selector(self.interrupted(_:)),
                                             name: AVAudioSession.interruptionNotification, object: nil)
      #endif
      NotificationCenter.default.addObserver(self, selector: #selector(self.reconfigured(_:)),
                                             name: .AVAudioEngineConfigurationChange, object: self.engine)
    }
  }

  func stop() {
    q.async {
      guard !self.ended else { return }
      self.sendJSON(["t": "stats"].merging(self.numbers().mapValues { $0 }) { a, _ in a })
      self.sendJSON(["t": "bye"])
      self.q.asyncAfter(deadline: .now() + .milliseconds(120)) { self.finish("hangup", nil) }
    }
  }

  /// Dictation: the microphone was tapped off. The stop sound plays at once
  /// and nothing more is heard; the computer finishes the phrase being said,
  /// sends its final words and `done`, and the line ends then (or thirty
  /// seconds after the last words that came: one short of memory took 13 for
  /// its first, and a line that broke is dialled again meanwhile), never before
  /// the sound has played out. Asked again while it waits, which is the app
  /// leaving the front, four seconds are left: the microphone is not kept
  /// open in a pocket.
  func end() {
    q.async {
      guard self.dictating, !self.ended else { return }
      let now = ProcessInfo.processInfo.systemUptime
      if self.ending {
        self.leaving = true
        self.endBy = min(self.endBy, now + 4)
        return
      }
      self.ending = true
      self.playCue("stop")
      self.endCueUntil = now + (Cues.buffer("stop").map {
        Double($0.frameLength) / $0.format.sampleRate } ?? 0)
      // Before `ready` the frames heard so far have not gone yet: they go
      // first, and the end after them (below, in `control`).
      if self.ready { self.sendJSON(["t": "end"]) }
      self.stopBy = now + 300
      self.waitForWords()
    }
  }

  /// The computer is getting on with the last words: thirty seconds more.
  private func waitForWords() {
    guard ending, !leaving else { return }
    endBy = min(ProcessInfo.processInfo.systemUptime + 30, stopBy)
  }

  private func finishDictation(_ reason: String) {
    guard !ended else { return }
    let left = endCueUntil - ProcessInfo.processInfo.systemUptime
    if left > 0 {
      q.asyncAfter(deadline: .now() + left) { self.finish(reason, nil) }
    } else {
      finish(reason, nil)
    }
  }

  /// Plays a cue, or the rest of it from frame `offset` when a rebuilt graph
  /// cut it off (`buildGraph`); `asked` is when it was first asked for.
  private func playCue(_ name: String, from offset: AVAudioFramePosition = 0, asked first: TimeInterval? = nil) {
    if !engine.isRunning, cuePlayer != nil {
      // Voice processing can leave the engine stopped just after it started,
      // until the graph is rebuilt for the new route (`reconfigured`): the
      // sound plays then, a moment later, rather than not at all.
      if (try? engine.start()) == nil || !engine.isRunning {
        log.notice("cue \(name, privacy: .public) waits for the audio graph")
        pendingCue = name
        return
      }
    }
    pendingCue = nil
    guard let whole = Cues.buffer(name), let player = cuePlayer, engine.isRunning,
          whole.format == player.outputFormat(forBus: 0),
          let buf = offset > 0 ? Cues.tail(whole, from: offset) : whole else {
      log.error("cue \(name, privacy: .public) not played: loaded \(Cues.buffer(name) != nil), engine running \(self.engine.isRunning)")
      return
    }
    let now = ProcessInfo.processInfo.systemUptime
    let asked = first ?? now
    cueGen &+= 1
    let gen = cueGen
    cue = (name, asked, now, offset)
    // `.dataPlayedBack`: called once the output has rendered the last of it,
    // not when it was queued, so the log says the sound was heard and when.
    // A player taken out of a rebuilt graph calls it too, early: that one is
    // a newer generation's to finish.
    player.scheduleBuffer(buf, at: nil, options: .interrupts, completionCallbackType: .dataPlayedBack) { [weak self] _ in
      guard let self else { return }
      let done = ProcessInfo.processInfo.systemUptime
      self.q.async {
        guard self.cueGen == gen else { return }
        self.cue = nil
        let since = Int((asked - self.began) * 1000), took = Int((done - asked) * 1000)
        log.notice("cue \(name, privacy: .public) played: started \(since) ms after the tap, played out in \(took) ms")
        self.emit(["type": "cue", "name": name, "ms": since, "played_ms": took])
      }
    }
    player.play()
    log.notice("cue \(name, privacy: .public) playing \(Int((asked - self.began) * 1000)) ms after the tap, from frame \(offset)")
  }

  private func emit(_ event: [String: Any]) {
    var e = event
    e["line"] = id
    emitRaw(e)
  }

  /// Another call is starting: end now, and leave the audio session to it.
  func replaced() {
    q.sync {
      guard !self.ended else { return }
      self.ownsSession = false
      self.sendJSON(["t": "bye"])
      self.finish("replaced", nil)
    }
  }

  func setMuted(_ on: Bool) { q.async { self.muted = on } }

  #if os(iOS)
  var categoryOptions: AVAudioSession.CategoryOptions {
    speaker ? [.defaultToSpeaker, .allowBluetooth] : [.allowBluetooth]
  }
  #endif

  func setSpeaker(_ on: Bool) {
    q.async {
      self.speaker = on
      guard !self.ended, !self.dictating, !self.opt.headless else { return }
      #if os(iOS)
      let s = AVAudioSession.sharedInstance()
      do {
        try s.setCategory(.playAndRecord, mode: .voiceChat, options: self.categoryOptions)
        try s.overrideOutputAudioPort(on ? .speaker : .none)
      } catch {
        log.error("speaker route change failed: \(error.localizedDescription, privacy: .public)")
      }
      #endif
    }
  }

  func setUrl(_ url: String) { q.async { self.opt.url = url } }

  /// `id` is the proposal that was on the screen when it was tapped.
  func confirm(_ yes: Bool, _ id: String) { q.async { self.sendJSON(["t": "confirm", "yes": yes, "id": id]) } }

  private func finish(_ reason: String, _ message: String?) {
    guard !ended else { return }
    TalkLine.level = (0, 0)               // the next call's ring starts still
    ended = true
    timer?.cancel(); timer = nil
    fileTimer?.cancel(); fileTimer = nil
    task?.cancel(with: .normalClosure, reason: nil)
    task = nil
    session.invalidateAndCancel()
    NotificationCenter.default.removeObserver(self)
    engine.stop()
    playout.reset()
    #if os(iOS)
    if ownsSession, !opt.headless {
      try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }
    #endif
    let n = numbers()
    log.notice("call \(self.callId ?? "-", privacy: .public) ended (\(reason, privacy: .public)): \(String(describing: n), privacy: .public)")
    NSLog("[talk] call %@ ended (%@): %@", callId ?? "-", reason, String(describing: n))
    phase = "ended"
    var e: [String: Any] = ["type": "ended", "reason": reason, "numbers": n]
    if let message { e["message"] = message }
    emit(e)
  }

  private func setPhase(_ p: String) {
    guard p != phase, !ended else { return }
    phase = p
    emit(["type": "phase", "phase": p])
  }

  private func numbers() -> [String: Any] {
    let s = latencies.sorted()
    var n: [String: Any] = [
      "turns": s.count, "underrunsMs": Int(Double(underrunSamples) / downRate * 1000), "reconnects": reconnects,
      "codec": codec, "seconds": Int(ProcessInfo.processInfo.systemUptime - began),
    ]
    n["msMedian"] = s.isEmpty ? NSNull() : s[s.count / 2]
    n["msP90"] = s.isEmpty ? NSNull() : s[min(s.count - 1, Int(Double(s.count) * 0.9))]
    n["msLast"] = latencies.last ?? NSNull()
    n["rttMs"] = rttMs ?? NSNull()
    return n
  }

  // MARK: audio

  private func startAudio() throws {
    #if os(iOS)
    let s = AVAudioSession.sharedInstance()
    try s.setCategory(.playAndRecord, mode: .voiceChat, options: categoryOptions)
    try? s.setPreferredIOBufferDuration(0.01)
    try s.setActive(true)
    if !dictating, !speaker {
      try? s.overrideOutputAudioPort(.none)
    }
    #endif
    try buildGraph()
  }

  private func buildGraph() throws {
    // A cue being played is cut off by the rebuild: where it got to is
    // worked out here and the rest plays once the graph is up again.
    var resume: (String, AVAudioFramePosition, TimeInterval)?
    if let c = cue, let whole = Cues.buffer(c.name) {
      let at = c.offset + AVAudioFramePosition((ProcessInfo.processInfo.systemUptime - c.at) * whole.format.sampleRate)
      if at < AVAudioFramePosition(whole.frameLength) { resume = (c.name, at, c.asked) }
      cue = nil
      cueGen &+= 1
    }
    engine.stop()
    if let sink { engine.detach(sink) }
    if let source { engine.detach(source) }
    if let cuePlayer { engine.detach(cuePlayer) }
    cuePlayer = nil
    // The echo canceller: without it the computer hears its own voice from
    // the speaker and takes it for the caller. It must be on before the
    // engine starts. The simulator has none; a call still works there.
    do { try engine.inputNode.setVoiceProcessingEnabled(true) } catch {
      log.notice("no voice processing: \(error.localizedDescription, privacy: .public)")
    }
    let hw = engine.inputNode.outputFormat(forBus: 0)
    hwFormat = hw
    resampler = nil
    let sinkNode = AVAudioSinkNode { [weak self] _, frames, buffers -> OSStatus in
      guard let self, frames > 0 else { return noErr }
      let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: buffers))
      guard let first = list.first, let base = first.mData else { return noErr }
      let n = Int(frames)
      let now = ProcessInfo.processInfo.systemUptime
      let copy = Data(bytes: base, count: n * MemoryLayout<Float>.size)
      self.q.async { self.captured(copy, n, at: now) }
      return noErr
    }
    let play = playout
    let out = AVAudioFormat(standardFormatWithSampleRate: downRate, channels: 1)!
    let sourceNode = AVAudioSourceNode(format: out) { _, _, frames, buffers -> OSStatus in
      let list = UnsafeMutableAudioBufferListPointer(buffers)
      guard let base = list.first?.mData?.assumingMemoryBound(to: Float.self) else { return noErr }
      play.render(base, Int(frames), now: ProcessInfo.processInfo.systemUptime)
      return noErr
    }
    engine.attach(sinkNode)
    engine.attach(sourceNode)
    if opt.audioFile == nil, hw.sampleRate > 0, hw.channelCount > 0 {
      engine.connect(engine.inputNode, to: sinkNode, format: hw)
    }
    engine.connect(sourceNode, to: engine.mainMixerNode, format: out)
    if dictating {
      // The sounds' player is in the graph before it starts: one attached to
      // a running engine was cut off after a few milliseconds.
      let p = AVAudioPlayerNode()
      engine.attach(p)
      engine.connect(p, to: engine.mainMixerNode, format: Cues.buffer("start")?.format
                     ?? AVAudioFormat(standardFormatWithSampleRate: 44100, channels: 2)!)
      cuePlayer = p
    }
    sink = sinkNode
    source = sourceNode
    engine.prepare()
    try engine.start()
    if let path = opt.audioFile, fileTimer == nil { startFile(path) }
    if let name = pendingCue { playCue(name) } else if let (name, at, asked) = resume { playCue(name, from: at, asked: asked) }
  }

  #if os(iOS)
  @objc private func interrupted(_ note: Notification) {
    guard let raw = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
          AVAudioSession.InterruptionType(rawValue: raw) == .ended else { return }
    q.async {
      guard !self.ended else { return }
      try? AVAudioSession.sharedInstance().setActive(true)
      try? self.buildGraph()
    }
  }
  #endif

  @objc private func reconfigured(_ note: Notification) {
    q.async {
      guard !self.ended else { return }
      log.notice("audio graph reconfigured")
      try? self.buildGraph()
    }
  }

  /// Microphone audio at the hardware's rate, off the audio thread.
  private func captured(_ data: Data, _ frames: Int, at now: TimeInterval) {
    guard !ended, let hw = hwFormat else { return }
    if resampler == nil {
      let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: hw.sampleRate, channels: 1, interleaved: false)!
      let want = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: upRate, channels: 1, interleaved: true)!
      resampler = AVAudioConverter(from: mono, to: want)
    }
    guard let conv = resampler,
          let inBuf = AVAudioPCMBuffer(pcmFormat: conv.inputFormat, frameCapacity: AVAudioFrameCount(frames)) else { return }
    inBuf.frameLength = AVAudioFrameCount(frames)
    data.withUnsafeBytes { raw in
      inBuf.floatChannelData![0].update(from: raw.bindMemory(to: Float.self).baseAddress!, count: frames)
    }
    let cap = AVAudioFrameCount(Double(frames) * upRate / hw.sampleRate) + 32
    guard let outBuf = AVAudioPCMBuffer(pcmFormat: conv.outputFormat, frameCapacity: cap) else { return }
    var given = false
    var err: NSError?
    conv.convert(to: outBuf, error: &err) { _, status in
      if given { status.pointee = .noDataNow; return nil }
      given = true
      status.pointee = .haveData
      return inBuf
    }
    let n = Int(outBuf.frameLength)
    guard n > 0, let p = outBuf.int16ChannelData?[0] else { return }
    if clockZero == 0 {
      // Sample 0 was at the microphone this long ago.
      #if os(iOS)
      let inLatency = AVAudioSession.sharedInstance().inputLatency
      #else
      let inLatency: TimeInterval = 0
      #endif
      clockZero = now - Double(frames) / hw.sampleRate - inLatency
    }
    feed(Array(UnsafeBufferPointer(start: p, count: n)))
  }

  /// 16 kHz int16, from the microphone or a file, into 20 ms frames.
  private func feed(_ samples: [Int16]) {
    pcm.append(contentsOf: samples)
    let n = Int(upRate) * frameMs / 1000
    while pcm.count >= n {
      let frame = Array(pcm[0..<n])
      pcm.removeFirst(n)
      let tMs = UInt32(truncatingIfNeeded: captured * 1000 / Int(upRate))
      captured += n
      var peak: Int16 = 0
      for i in stride(from: 0, to: n, by: 4) { peak = max(peak, abs(frame[i] == Int16.min ? Int16.max : frame[i])) }
      micPeak = max(micPeak, Float(peak) / 32768)
      if dictating && ending { continue }
      if dictating { keep.heard(frame, tMs) }
      guard ready, !muted else { continue }
      sendUp(frame, tMs)
    }
  }

  private func sendUp(_ frame: [Int16], _ tMs: UInt32) {
    let packet: Data?
    if codec == "opus" {
      packet = opus?.encode(frame)
    } else {
      packet = frame.withUnsafeBufferPointer { Data(buffer: $0) }
    }
    guard let packet else { return }
    seq &+= 1
    var head = Data(capacity: 9 + packet.count)
    head.append(0x01)
    withUnsafeBytes(of: seq.bigEndian) { head.append(contentsOf: $0) }
    withUnsafeBytes(of: tMs.bigEndian) { head.append(contentsOf: $0) }
    head.append(packet)
    task?.send(.data(head)) { _ in }
  }

  /// Development: a recording in the microphone's place, in real time.
  private func startFile(_ path: String) {
    guard let file = try? AVAudioFile(forReading: URL(fileURLWithPath: path)),
          let buf = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: AVAudioFrameCount(file.length)),
          (try? file.read(into: buf)) != nil, let ch = buf.floatChannelData?[0] else {
      log.error("cannot read \(path, privacy: .public)")
      return
    }
    let step = file.processingFormat.sampleRate / upRate
    var out: [Int16] = []
    var x = 0.0
    while Int(x) < Int(buf.frameLength) {
      out.append(Int16(max(-1, min(1, ch[Int(x)])) * 32767))
      x += step
    }
    fileSamples = out
    filePos = 0
    clockZero = ProcessInfo.processInfo.systemUptime
    let t = DispatchSource.makeTimerSource(queue: q)
    t.schedule(deadline: .now() + .milliseconds(20), repeating: .milliseconds(20), leeway: .milliseconds(1))
    t.setEventHandler { [weak self] in
      guard let self else { return }
      let n = Int(upRate) * frameMs / 1000
      var frame = [Int16](repeating: 0, count: n)
      if self.callId != nil, self.filePos < self.fileSamples.count {
        let k = min(n, self.fileSamples.count - self.filePos)
        frame.replaceSubrange(0..<k, with: self.fileSamples[self.filePos..<self.filePos + k])
        self.filePos += k
      }
      self.feed(frame)
    }
    t.resume()
    fileTimer = t
  }

  // MARK: the socket

  private func dial() {
    guard !ended, let url = URL(string: opt.url) else { finish("url", nil); return }
    ready = false
    loading = false
    dialledAt = ProcessInfo.processInfo.systemUptime
    heardAt = dialledAt
    pingAt.removeAll()
    if dictating { keep.dialled() }
    let t = session.webSocketTask(with: url)
    task = t
    t.resume()
    var hello: [String: Any] = ["t": "hello", "v": 1, "kind": opt.kind, "lang": opt.lang,
                                "codecs": opus != nil ? ["opus", "pcm16"] : ["pcm16"]]
    if let c = opt.chatId { hello["chat_id"] = c }
    if dictating { hello["mode"] = "dictate" } else if let id = callId { hello["resume"] = id }
    sendJSON(hello)
    receive(t)
  }

  private func receive(_ t: URLSessionWebSocketTask) {
    t.receive { [weak self] result in
      guard let self else { return }
      self.q.async {
        guard t === self.task, !self.ended else { return }
        switch result {
        case .failure:
          self.closed(t.closeCode)
        case .success(let msg):
          self.heardAt = ProcessInfo.processInfo.systemUptime
          switch msg {
          case .data(let d): self.audio(d)
          case .string(let s): self.control(s)
          @unknown default: break
          }
          self.receive(t)
        }
      }
    }
  }

  func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                  didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
    q.async {
      guard webSocketTask === self.task, !self.ended else { return }
      self.closed(closeCode)
    }
  }

  private func closed(_ code: URLSessionWebSocketTask.CloseCode) {
    if code.rawValue == 4401 { finish("refused", "this phone is no longer paired"); return }
    // A dictation closed in so many words is over: another one took its place.
    if dictating, code == .normalClosure, !doneSeen { finishDictation("lost"); return }
    lost()
  }

  /// The socket went and nobody said goodbye: come back to the same call.
  private func lost() {
    guard !ended, retryAt == 0 else { return }
    // After `done` the computer closes the socket: the line is already
    // ending, once the stop sound has played out.
    if dictating, doneSeen { return }
    let now = ProcessInfo.processInfo.systemUptime
    if lostAt == 0 { lostAt = now; reconnects += 1 }
    // A dictation that has begun is dialled again for as long as the person
    // talks, and after that until `endBy`: all they said is still here (`keep`).
    if callId == nil ? now - began > 12 : !dictating && now - lostAt > 22 {
      finish("lost", nil)
      return
    }
    ready = false
    task?.cancel(with: .goingAway, reason: nil)
    task = nil
    setPhase("reconnecting")
    retryAt = now + min(1.5, 0.25 * Double(1 + reconnects))
  }

  private func sendJSON(_ obj: [String: Any]) {
    guard let t = task, let d = try? JSONSerialization.data(withJSONObject: obj),
          let s = String(data: d, encoding: .utf8) else { return }
    t.send(.string(s)) { _ in }
  }

  private func audio(_ d: Data) {
    guard d.count > 7, d[d.startIndex] == 0x02 else { return }
    let b = d.startIndex
    let utt = Int(d[b + 5]) << 8 | Int(d[b + 6])
    let packet = d.subdata(in: (b + 7)..<d.endIndex)
    if codec == "opus" {
      if let s = opus?.decode(packet) { playout.append(utt, s) }
    } else {
      let n = packet.count / 2
      var s = [Float](repeating: 0, count: n)
      packet.withUnsafeBytes { raw in
        let p = raw.bindMemory(to: Int16.self)
        for i in 0..<n { s[i] = Float(Int16(littleEndian: p[i])) / 32768 }
      }
      playout.append(utt, s)
    }
  }

  private func control(_ text: String) {
    guard let d = text.data(using: .utf8),
          let m = try? JSONSerialization.jsonObject(with: d) as? [String: Any], let t = m["t"] as? String else { return }
    switch t {
    case "preparing":
      loading = true
      setPhase("preparing")
    case "ready":
      let resumed = (m["resumed"] as? Bool) == true || callId != nil
      callId = m["call"] as? String
      if let c = m["codec"] as? String { codec = c }
      ready = true
      lostAt = 0
      remotePhase = "listening"
      if !dictating, resumed { playout.resumed() }
      setPhase(!dictating && playout.speaking ? "speaking" : "listening")
      if dictating {
        // In one go, and on a slow line the ping behind it is answered late:
        // one goes along with every second of it, and the answers say how far
        // it has got. Their number is 0.
        for (i, f) in keep.frames.enumerated() {
          sendUp(f.pcm, f.t)
          if i % 50 == 49 { sendJSON(["t": "ping", "n": 0]) }
        }
        if ending { sendJSON(["t": "end"]) }
      }
    case "state":
      waitForWords()
      if let s = m["s"] as? String {
        remotePhase = s
        if !(s == "listening" && playout.speaking) { setPhase(s) }
      }
    case "utt":
      if let u = m["utt"] as? Int, let e = m["eos_t"] as? Int { eosByUtt[u] = e }
    case "utt_end":
      if let u = m["utt"] as? Int { playout.end(u) }
    case "hold":
      playout.hold(true)
    case "resume":
      playout.hold(false)
    case "flush":
      if let u = m["utt"] as? Int { playout.flush(u) }
    case "caption":
      var e: [String: Any] = ["type": "caption", "who": m["who"] ?? "divan", "text": m["text"] ?? ""]
      if let f = m["final"] { e["final"] = f }
      if let dr = m["dropped"] { e["dropped"] = dr }
      emit(e)
    case "pending":
      emit(["type": "pending", "verb": m["verb"] ?? NSNull(), "title": m["title"] ?? "", "text": m["text"] ?? "",
            "chatId": m["chat_id"] ?? NSNull(), "id": m["id"] ?? ""])
    case "open":
      emit(["type": "open", "chatId": m["chat_id"] ?? "", "requestId": m["request_id"] ?? NSNull()])
    case "pong":
      if m["n"] as? Int == 0 { waitForWords() }
      if let n = m["n"] as? Int, let at = pingAt.removeValue(forKey: n) {
        let ms = Int((ProcessInfo.processInfo.systemUptime - at) * 1000)
        rttMs = ms
        rtts.append(ms)
        if rtts.count > 8 { rtts.removeFirst() }
        retune()
      }
    case "words":
      waitForWords()
      let final = (m["final"] as? Bool) ?? false
      let n = keep.words(m["n"] as? Int ?? 0, final: final, eos: m["eos_t"] as? Int)
      var e: [String: Any] = ["type": "words", "n": n, "text": m["text"] ?? "", "final": final]
      if let eos = m["eos_t"] as? Int, clockZero > 0 {
        // From the end of the phrase at the microphone to its words here.
        e["ms"] = Int((ProcessInfo.processInfo.systemUptime - clockZero) * 1000) - eos
      }
      emit(e)
    case "done":
      doneSeen = true
      finishDictation("done")
    case "error":
      if dictating, callId != nil { lost() } else { finish("error", m["message"] as? String) }
    case "bye":
      finish((m["reason"] as? String) ?? "bye", nil)
    default:
      break
    }
  }

  /// How much of an answer to hold before playing it: the spread of the
  /// recent round trips, plus what running dry has taught.
  private func retune() {
    // The two worst are left out: one lost packet is not the line.
    let r = rtts.sorted()
    let spread = r.isEmpty ? 0 : r[max(0, r.count - 3)] - r[0]
    playout.setPrebuffer(ms: minPrebufferMs + spread + bumpMs)
  }

  // MARK: every 20 ms

  private func tick() {
    guard !ended else { return }
    ticks += 1
    let now = ProcessInfo.processInfo.systemUptime
    if retryAt != 0, now >= retryAt {
      retryAt = 0
      dial()
    }
    if ending, !doneSeen, now >= endBy {
      endBy = .infinity
      finishDictation("timeout")
      return
    }
    // A line can stop carrying anything and never close. The pings below are
    // answered at once, so eight quiet seconds are a dead line. Not after the
    // app itself stood still: that silence was the phone's.
    if tickedAt != 0, now - tickedAt > 3 { heardAt = now; dialledAt = now }
    tickedAt = now
    if retryAt == 0, ready ? now - heardAt > 8 : now - dialledAt > (loading ? 180 : callId == nil ? 60 : 10) {
      log.notice("the line went quiet: dialling again")
      lost()
    }
    let r = playout.take()
    underrunSamples += r.underrunSamples
    if r.underrunSamples > 0, bumpMs < 180 { bumpMs += 60; retune() }
    #if os(iOS)
    let outLatency = opt.headless ? 0 : AVAudioSession.sharedInstance().outputLatency
    #else
    let outLatency: TimeInterval = 0
    #endif
    for f in r.first {
      setPhase("speaking")
      guard let eos = eosByUtt.removeValue(forKey: f.utt), clockZero > 0 else { continue }
      // Both ends on the capture clock: the sample reaches the ear `outLatency` after it is rendered.
      let ms = Int((f.at + outLatency - clockZero) * 1000) - eos
      if ms > 0 && ms < 60000 {
        latencies.append(ms)
        sendJSON(["t": "first", "utt": f.utt, "ms": ms])
        NSLog("[talk] answer %d: %d ms from end of speech to first sound", f.utt, ms)
        emit(["type": "numbers", "numbers": numbers()])
      }
    }
    for u in r.played {
      if bumpMs > 0 { bumpMs -= 10; retune() }
      var played: [String: Any] = ["t": "played", "utt": u]
      if clockZero > 0 {
        played["t_ms"] = Int((ProcessInfo.processInfo.systemUptime + outLatency - clockZero) * 1000)
      }
      sendJSON(played)
    }
    if !playout.speaking, phase == "speaking", remotePhase == "listening" { setPhase("listening") }
    // A dictation's box draws its waveform from these: more often than a call needs.
    if ticks % (dictating ? 2 : 5) == 0 {
      let mic = muted ? 0 : min(1, micPeak * 2.5), out = min(1, r.peak * 2.5)
      TalkLine.level = (Double(mic), Double(out))
      emit(["type": "level", "mic": mic, "out": out])
      micPeak = 0
    }
    // Often at first, so the line is known before the first answer; then every two seconds.
    if ready, ticks % (ticks < 200 ? 15 : 100) == 0 {
      pingN += 1
      pingAt[pingN] = now
      if pingAt.count > 8 { pingAt.removeAll() }
      sendJSON(["t": "ping", "n": pingN])
    }
  }
}
