import type { Project, StepInfo } from '../../api/types'

export interface StepProps {
  projectId: string
  project: Project
  step: StepInfo | undefined
  steps: StepInfo[]
}
