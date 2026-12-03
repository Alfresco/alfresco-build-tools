import * as core from '@actions/core'
import { homedir } from 'os'
import { expandHome, parseList } from './stats'

export interface Inputs {
  roots: string[]
  include: string[]
  exclude: string[]
  label: string
}

export function readInputs(): Inputs {
  const home = homedir()
  return {
    roots: parseList(core.getInput('path', { required: true })).map(p => expandHome(p, home)),
    include: parseList(core.getInput('include')),
    exclude: parseList(core.getInput('exclude')),
    label: core.getInput('label') || 'cache',
  }
}
