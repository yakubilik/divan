"""Talk: a realtime spoken conversation between the phone and this computer.

The phone opens one WebSocket (`/talk`) through whichever door it already uses
and sends 20 ms Opus frames; the daemon relays them to the talk engine, a
separate process that owns the models that hear and speak (voice activity,
end of turn, speech recognition, speech synthesis) and may be shared by every
daemon on the machine. The daemon asks Claude what to answer (`talker.py`) and
keeps what must not be left to a model: what the caller may do by voice, and
the spoken confirmation without which nothing is allowed, denied or stopped. `docs/TALK.md` is the design, with the measurements behind it.
"""
