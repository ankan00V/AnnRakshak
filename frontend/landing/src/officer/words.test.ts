import { rereadSaid } from './words'

// What the supervisor is told after pressing "re-read". A press that read
// nothing used to say it had read every case it skipped.

describe('the re-read message', () => {
  it('does not claim a re-read for cases the model could not read', () => {
    const said = rereadSaid({ reread: 0, skipped: 2, left: 0, actions: {} })
    expect(said).not.toMatch(/cases? read again/)
    expect(said).toMatch(/2 cases left as decided/)
  })

  it('says how many it read, and how many are still to go', () => {
    const said = rereadSaid({ reread: 3, skipped: 0, left: 5, actions: { now_confident: 1 } })
    expect(said).toMatch(/^3 cases read again\. 1 the model is now sure of/)
    expect(said).toMatch(/5 more cases to go/)
    expect(said).toMatch(/no farmer was told anything/)
  })

  it('says the queue is current when there was nothing to read', () => {
    expect(rereadSaid({ reread: 0, skipped: 0, left: 0, actions: {} })).toBe(
      'Every open case was read by the model now deployed.')
  })
})
