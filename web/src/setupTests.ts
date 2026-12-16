import { configure } from '@testing-library/react'

// Coverage and a loaded machine make the tests slower, so a find or a waitFor waits up to 5 s.
configure({ asyncUtilTimeout: 5000 })

// jsdom has no showModal() or close(). These stand-ins only set the open attribute.
// The node environment of lint.test.ts has no DOM.
if (typeof HTMLDialogElement !== 'undefined') {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute('open', '')
  }
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute('open')
  }
}
