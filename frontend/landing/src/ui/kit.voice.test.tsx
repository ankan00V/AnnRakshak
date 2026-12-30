// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { act, fireEvent, render } from '@testing-library/react'
import { api } from '../api/client'
import { ListenButton, VoiceButton } from './kit'

// Leaving a screen must take its microphone and its voice with it: the mic
// light stayed on and a clip was uploaded after the farmer had gone, or a
// reading arrived late and spoke on another screen with no button to stop it.

class FakeRecorder {
  static last: FakeRecorder | null = null
  state = 'inactive'
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  constructor() { FakeRecorder.last = this }
  start() { this.state = 'recording' }
  stop() {
    this.state = 'inactive'
    this.ondataavailable?.({ data: new Blob(['x']) })
    this.onstop?.()
  }
}

afterEach(() => vi.unstubAllGlobals())

describe('the microphone', () => {
  it('is switched off, and nothing uploaded, when the screen goes away mid-recording', async () => {
    const track = { stop: vi.fn() }
    Object.defineProperty(navigator, 'mediaDevices', {
      value: { getUserMedia: vi.fn(async () => ({ getTracks: () => [track] })) }, configurable: true,
    })
    vi.stubGlobal('MediaRecorder', FakeRecorder)
    const stt = vi.spyOn(api, 'stt').mockResolvedValue({ transcript: 'hello' })
    const onText = vi.fn()
    const { getByRole, unmount } = render(<VoiceButton lang="en" onText={onText} label="Speak" recordingLabel="Stop" />)
    await act(async () => { fireEvent.click(getByRole('button', { name: 'Speak' })) })
    expect(FakeRecorder.last?.state).toBe('recording')

    unmount()
    expect(track.stop).toHaveBeenCalled()
    await new Promise((r) => setTimeout(r, 0))
    expect(stt).not.toHaveBeenCalled()
    expect(onText).not.toHaveBeenCalled()
  })
})

describe('a reading aloud', () => {
  it('is not played when it arrives after the screen has gone', async () => {
    let arrive: (b: Blob) => void = () => undefined
    const tts = vi.spyOn(api, 'tts').mockImplementation(() => new Promise((r) => { arrive = r }))
    const played = vi.fn(async () => undefined)
    vi.stubGlobal('Audio', vi.fn(function (this: { play: () => Promise<void>; pause: () => void }) {
      this.play = played
      this.pause = () => undefined
    }))
    const { getByRole, unmount } = render(<ListenButton text="Spray in the evening" lang="en" label="Listen" stopLabel="Stop" />)
    await act(async () => { fireEvent.click(getByRole('button', { name: 'Listen' })) })
    expect(tts).toHaveBeenCalled()
    expect((tts.mock.calls[0][2] as AbortSignal).aborted).toBe(false)

    unmount()
    expect((tts.mock.calls[0][2] as AbortSignal).aborted).toBe(true)
    await act(async () => { arrive(new Blob(['mp3'])) })
    expect(played).not.toHaveBeenCalled()
  })
})
