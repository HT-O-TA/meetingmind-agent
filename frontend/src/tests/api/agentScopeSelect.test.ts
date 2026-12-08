import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { expect, it, vi } from 'vitest'
import AgentScopeSelect from '@/components/AgentScopeSelect.vue'

it('requests older pages and retains selected items during remote search', async () => {
  const select = defineComponent({
    props: ['remoteMethod'],
    emits: ['visible-change'],
    template: '<div><slot /><slot name="footer" /></div>',
  })
  const fetchPage = vi.fn(async ({ keyword, page }) => ({
    data: keyword ? [{ id: 7, label: 'Found' }] : [{ id: page, label: `Page ${page}` }],
    total_pages: keyword ? 1 : 6,
  }))
  const picker = mount(AgentScopeSelect, {
    props: { fetchPage, modelValue: [1], multiple: true, itemLabel: 'Document' },
    global: { stubs: {
      ElSelect: select,
      ElOption: { props: ['label'], template: '<span>{{ label }}</span>' },
      ElButton: { template: '<button><slot /></button>' },
    } },
  })
  const dropdown = picker.findComponent(select)
  dropdown.vm.$emit('visible-change', true)
  await flushPromises()
  await picker.findAll('button')[1].trigger('click')
  await flushPromises()
  expect(fetchPage).toHaveBeenLastCalledWith({ keyword: '', page: 2, page_size: 20 })
  expect(picker.text()).toContain('Page 1')
  expect(picker.text()).toContain('Page 2')
  await dropdown.props('remoteMethod')('older')
  await flushPromises()
  expect(fetchPage).toHaveBeenLastCalledWith({ keyword: 'older', page: 1, page_size: 20 })
  expect(picker.text()).toContain('Found')
  expect(picker.text()).toContain('Page 1')
  picker.unmount()
})
