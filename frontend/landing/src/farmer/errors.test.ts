// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { ApiError } from '../api/client'
import { makeT } from '../lib/i18n'
import { farmerMessage } from './errors'

// A farmer reads every failure in their own language. The server's English,
// a pydantic list and the bare word "offline" must never reach the screen.
const en = makeT('en')

describe('what a farmer is told when a request fails', () => {
  it('says no signal in words, not "offline"', () => {
    expect(farmerMessage(new ApiError(0, 'offline'), en, 'en')).toBe(en('offline'))
    expect(farmerMessage(new TypeError('Failed to fetch'), en, 'en')).toBe(en('offline'))
  })

  it('reads a refusal by its code, whatever English the server sent with it', () => {
    const e = new ApiError(422, 'could not read the image — try another photo', undefined, 'image_unreadable')
    expect(farmerMessage(e, en, 'en')).toBe(en('errImageUnreadable'))
    expect(farmerMessage(new ApiError(502, 'email not sent', undefined, 'email_not_sent'), en, 'en')).toBe(en('errEmailNotSent'))
  })

  it('never shows a validation list or a bare code', () => {
    expect(farmerMessage(new ApiError(422, '[{"type":"missing","loc":["body","lat"]}]'), en, 'en')).toBe(en('errGeneric'))
    expect(farmerMessage(new ApiError(409, 'some_new_code', undefined, 'some_new_code'), en, 'en')).toBe(en('errGeneric'))
  })

  it('does not put English on a Marathi screen', () => {
    const mr = (k: string) => `mr:${k}`
    expect(farmerMessage(new ApiError(404, 'farm not found'), mr, 'mr')).toBe('mr:errGeneric')
    expect(farmerMessage(new ApiError(500, 'Internal Server Error'), mr, 'mr')).toBe('mr:errServer')
    expect(farmerMessage(new ApiError(429, 'too many requests'), mr, 'mr')).toBe('mr:errBusy')
  })

  it('passes on a sentence the server wrote in the farmer\'s language', () => {
    expect(farmerMessage(new ApiError(409, 'हा प्रश्न आधीच सुटला आहे.'), (k) => k, 'mr')).toBe('हा प्रश्न आधीच सुटला आहे.')
  })
})
