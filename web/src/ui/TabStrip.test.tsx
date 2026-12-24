import { render, screen } from '@testing-library/preact'
import userEvent from '@testing-library/user-event'
import { useState } from 'preact/hooks'
import { expect, test } from 'vitest'
import { TabPanels, TabStrip } from './TabStrip'

const tabs = [
  { id: 'a', label: 'First' },
  { id: 'b', label: 'Second' },
  { id: 'c', label: 'Third' },
]

function Sample({ keepMounted }: { keepMounted?: boolean }) {
  const [selected, select] = useState('a')
  return (
    <>
      <TabStrip label="Sample" idBase="s" tabs={tabs} selected={selected} onSelect={select} />
      <TabPanels
        idBase="s"
        ids={tabs.map((tab) => tab.id)}
        selected={selected}
        keepMounted={keepMounted}
        render={(id) => <input aria-label={`field ${id}`} />}
      />
    </>
  )
}

const tab = (name: string) => screen.getByRole('tab', { name })

test('has the roles that tie tabs to their panel', () => {
  render(<Sample />)
  expect(screen.getByRole('tablist', { name: 'Sample' })).toBeInTheDocument()
  expect(tab('First')).toHaveAttribute('aria-selected', 'true')
  expect(tab('Second')).toHaveAttribute('aria-selected', 'false')
  const panel = screen.getByRole('tabpanel')
  expect(panel).toHaveAccessibleName('First')
  expect(tab('First')).toHaveAttribute('aria-controls', panel.id)
})

test('works with the arrow keys, Home, and End, with one tab in the tab order', async () => {
  const user = userEvent.setup()
  render(<Sample />)
  await user.tab()
  expect(tab('First')).toHaveFocus()
  for (const [key, name] of [
    ['{ArrowRight}', 'Second'],
    ['{ArrowDown}', 'Third'],
    ['{ArrowRight}', 'First'],
    ['{ArrowLeft}', 'Third'],
    ['{Home}', 'First'],
    ['{ArrowUp}', 'Third'],
    ['{Home}', 'First'],
    ['{End}', 'Third'],
  ] as const) {
    await user.keyboard(key)
    expect(tab(name)).toHaveFocus()
    expect(tab(name)).toHaveAttribute('aria-selected', 'true')
  }
  expect(screen.getAllByRole('tab').filter((t) => t.tabIndex === 0)).toEqual([tab('Third')])
})

test('by default only the shown panel is mounted', async () => {
  const user = userEvent.setup()
  render(<Sample />)
  await user.click(tab('Second'))
  expect(screen.queryByLabelText('field a')).not.toBeInTheDocument()
})

test('can keep the panels that were visited', async () => {
  const user = userEvent.setup()
  render(<Sample keepMounted />)
  expect(screen.queryByLabelText('field b')).not.toBeInTheDocument()
  await user.type(screen.getByLabelText('field a'), 'kept')
  await user.click(tab('Second'))
  expect(screen.getByLabelText('field a')).not.toBeVisible()
  await user.click(tab('First'))
  expect(screen.getByLabelText('field a')).toHaveValue('kept')
})
