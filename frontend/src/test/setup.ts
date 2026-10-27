import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// globals у Vitest выключены, поэтому Testing Library не видит afterEach и сама
// не убирает отрисованное после теста.
afterEach(() => {
  cleanup()
})
