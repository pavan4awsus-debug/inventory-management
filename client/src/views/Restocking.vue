<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div v-if="placedOrder" class="success-banner">
        <span>
          {{ t('restocking.orderPlaced', {
            orderNumber: placedOrder.order_number,
            total: formatMoney(placedOrder.total_value),
            date: formatDate(placedOrder.expected_delivery)
          }) }}
        </span>
        <router-link to="/orders" class="banner-link">{{ t('restocking.viewOrders') }}</router-link>
      </div>
      <div v-if="submitError" class="error">{{ submitError }}</div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.budgetLabel') }}</h3>
          <span class="budget-display">{{ formatMoney(budget) }}</span>
        </div>
        <div class="budget-controls">
          <input
            v-model.number="budget"
            type="range"
            :min="0"
            :max="MAX_BUDGET"
            :step="5000"
            class="budget-slider"
            :aria-label="t('restocking.budgetLabel')"
          />
          <input
            :value="budget"
            type="number"
            :min="0"
            :max="MAX_BUDGET"
            :step="5000"
            class="budget-number"
            :aria-label="t('restocking.budgetLabel')"
            @change="onBudgetInput"
          />
          <!-- The input is always USD, even when amounts display in yen -->
          <span class="budget-unit">USD</span>
        </div>
        <p class="hint">{{ t('restocking.budgetHint') }}</p>
      </div>

      <div class="stats-grid">
        <div :class="['stat-card', { danger: isOverBudget }]">
          <div class="stat-label">{{ t('restocking.selectedTotal') }}</div>
          <div class="stat-value">{{ formatMoney(selectedTotal) }}</div>
        </div>
        <div :class="['stat-card', isOverBudget ? 'danger' : 'success']">
          <div class="stat-label">{{ t('restocking.budgetRemaining') }}</div>
          <div class="stat-value">{{ formatMoney(remainingBudget) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.itemsSelected') }}</div>
          <div class="stat-value">{{ selectedLines.length }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.longestLeadTime') }}</div>
          <div class="stat-value">{{ t('orders.daysCount', { count: longestLeadTime }) }}</div>
        </div>
      </div>

      <div v-if="isOverBudget" class="over-budget-message">
        {{ t('restocking.overBudget', { amount: formatMoney(-remainingBudget) }) }}
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendedItems') }}</h3>
          <button
            class="place-order-btn"
            :disabled="!canPlaceOrder"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>
        <div v-if="rows.length === 0" class="empty">{{ t('restocking.noItems') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.include') }}</th>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.itemName') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.forecast') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.sku" :class="{ dimmed: !row.selected }">
                <td>
                  <input
                    type="checkbox"
                    :checked="row.included"
                    :aria-label="row.sku"
                    @change="setIncluded(row, $event.target.checked)"
                  />
                </td>
                <td><strong>{{ row.sku }}</strong></td>
                <td>{{ translateProductName(row.name) }}</td>
                <td>
                  <span :class="['badge', row.trend]">{{ t(`trends.${row.trend}`) }}</span>
                </td>
                <td>{{ row.forecast }}</td>
                <td>
                  <input
                    type="number"
                    min="0"
                    step="1"
                    class="qty-input"
                    :value="row.quantity"
                    :aria-label="`${row.sku} ${t('restocking.table.quantity')}`"
                    @change="setQuantity(row.sku, $event.target.value)"
                  />
                </td>
                <td>{{ formatUnitCost(row.unitCost) }}</td>
                <td>{{ t('orders.daysCount', { count: row.leadTime }) }}</td>
                <td><strong>{{ formatMoney(row.quantity * row.unitCost) }}</strong></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, watch, onMounted } from 'vue'
import { api } from '../api'
import { useFilters } from '../composables/useFilters'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

const MAX_BUDGET = 500000

// Trend priority: growing demand is restocked first
const TREND_RANK = { increasing: 0, stable: 1, decreasing: 2 }

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, currentLocale, translateProductName } = useI18n()
    const { selectedLocation, selectedCategory, getCurrentFilters } = useFilters()

    const loading = ref(true)
    const error = ref(null)
    const submitError = ref(null)
    const submitting = ref(false)
    const placedOrder = ref(null)
    const allForecasts = ref([])
    const inventoryItems = ref([])

    // Budget is always stored in USD; only the display is converted
    const budget = ref(100000)
    // User edits keyed by sku: { included?: boolean, quantity?: number }
    const overrides = ref({})

    const formatMoney = (amount) => formatCurrency(amount, currentCurrency.value)
    // Unit costs can be fractional, so show cents instead of rounding to whole dollars
    const formatUnitCost = (amount) => formatCurrencyWithDecimals(amount, currentCurrency.value, 2)

    const formatDate = (dateString) => {
      const date = new Date(dateString)
      if (isNaN(date.getTime())) return ''
      return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
        year: 'numeric',
        month: 'short',
        day: 'numeric'
      })
    }

    // Guard against zero current demand, which would make the sort order undefined (NaN)
    const getGrowth = (f) =>
      f.current_demand > 0 ? (f.forecasted_demand - f.current_demand) / f.current_demand : 0

    // Same filtering as Demand.vue: restrict forecasts to SKUs in the filtered inventory
    const forecasts = computed(() => {
      if (selectedLocation.value === 'all' && selectedCategory.value === 'all') {
        return allForecasts.value
      }
      const validSkus = new Set(inventoryItems.value.map(item => item.sku))
      return allForecasts.value.filter(f => validSkus.has(f.item_sku))
    })

    // Greedy recommendation: rank by trend (increasing > stable > decreasing), then by
    // growth % descending. Walk the ranked list buying the full forecast quantity while it
    // fits the remaining budget. The first item that does not fit is partially filled with
    // as many units as the leftover affords; every item after that gets 0 so lower-priority
    // items never use up money meant for higher-priority ones.
    const recommendation = computed(() => {
      const sorted = [...forecasts.value].sort((a, b) => {
        const rankDiff = (TREND_RANK[a.trend] ?? 3) - (TREND_RANK[b.trend] ?? 3)
        if (rankDiff !== 0) return rankDiff
        return getGrowth(b) - getGrowth(a)
      })

      let remaining = budget.value
      let exhausted = false
      return sorted.map(f => {
        let quantity = 0
        if (!exhausted) {
          const fullCost = f.forecasted_demand * f.unit_cost
          if (fullCost <= remaining) {
            quantity = f.forecasted_demand
            remaining -= fullCost
          } else {
            quantity = Math.max(0, Math.floor(remaining / f.unit_cost))
            exhausted = true
          }
        }
        return { forecast: f, quantity }
      })
    })

    // Recommendation with the user's overrides applied on top
    const rows = computed(() => {
      return recommendation.value.map(({ forecast: f, quantity: recommended }) => {
        const o = overrides.value[f.item_sku] || {}
        const quantity = o.quantity !== undefined ? o.quantity : recommended
        const included = o.included !== undefined ? o.included : recommended > 0
        return {
          sku: f.item_sku,
          name: f.item_name,
          trend: f.trend,
          forecast: f.forecasted_demand,
          unitCost: f.unit_cost,
          leadTime: f.lead_time_days,
          quantity,
          included,
          // A row only counts toward the order when checked and quantity > 0
          selected: included && quantity > 0
        }
      })
    })

    const selectedLines = computed(() => rows.value.filter(r => r.selected))
    const selectedTotal = computed(() =>
      selectedLines.value.reduce((sum, r) => sum + r.quantity * r.unitCost, 0)
    )
    const remainingBudget = computed(() => budget.value - selectedTotal.value)
    // Small epsilon avoids float noise flagging an exact-fit order as over budget
    const isOverBudget = computed(() => selectedTotal.value > budget.value + 0.005)
    // The order ships as one delivery, so it arrives with the slowest line
    const longestLeadTime = computed(() =>
      selectedLines.value.reduce((max, r) => Math.max(max, r.leadTime), 0)
    )
    const canPlaceOrder = computed(() =>
      selectedLines.value.length > 0 && !isOverBudget.value && !submitting.value
    )

    const clampBudget = (value) => {
      const n = Number(value)
      if (!Number.isFinite(n)) return 0
      // Whole dollars only, so the client's budget check can't disagree with the server's
      return Math.min(MAX_BUDGET, Math.max(0, Math.round(n)))
    }

    const onBudgetInput = (event) => {
      budget.value = clampBudget(event.target.value)
      // Keep the field in sync when the typed value was clamped
      event.target.value = budget.value
    }

    // A new budget means a new recommendation; stale manual edits would hide it
    watch(budget, () => {
      overrides.value = {}
      placedOrder.value = null
    })

    const setIncluded = (row, included) => {
      placedOrder.value = null
      // Checking a row with no quantity would leave it excluded, so fill in its forecast
      const quantity = included && row.quantity === 0 ? row.forecast : row.quantity
      overrides.value = {
        ...overrides.value,
        [row.sku]: { included, quantity }
      }
    }

    const setQuantity = (sku, raw) => {
      placedOrder.value = null
      const quantity = Math.max(0, Math.floor(Number(raw)) || 0)
      // Typing a positive quantity checks the row; zero unchecks it
      overrides.value = {
        ...overrides.value,
        [sku]: { included: quantity > 0, quantity }
      }
    }

    const loadData = async () => {
      try {
        loading.value = true
        error.value = null
        const filters = getCurrentFilters()
        const [forecastsData, inventoryData] = await Promise.all([
          api.getDemandForecasts(),
          api.getInventory({ warehouse: filters.warehouse, category: filters.category })
        ])
        allForecasts.value = forecastsData
        inventoryItems.value = inventoryData
        overrides.value = {}
      } catch (err) {
        error.value = t('restocking.loadError') + ': ' + err.message
        console.error('Restocking load error:', err)
      } finally {
        loading.value = false
      }
    }

    const placeOrder = async () => {
      if (!canPlaceOrder.value) return
      submitting.value = true
      submitError.value = null
      try {
        placedOrder.value = await api.createRestockingOrder({
          budget: budget.value,
          items: selectedLines.value.map(({ sku, quantity }) => ({ sku, quantity }))
        })
        overrides.value = {}
      } catch (err) {
        placedOrder.value = null
        // Validation errors (422) return detail as an array; only show plain-string messages
        const detail = err.response?.data?.detail
        submitError.value = typeof detail === 'string' ? detail : t('restocking.submitError')
      } finally {
        submitting.value = false
      }
    }

    watch([selectedLocation, selectedCategory], loadData)

    onMounted(loadData)

    return {
      t,
      MAX_BUDGET,
      loading,
      error,
      submitError,
      submitting,
      placedOrder,
      budget,
      rows,
      selectedLines,
      selectedTotal,
      remainingBudget,
      isOverBudget,
      longestLeadTime,
      canPlaceOrder,
      formatMoney,
      formatUnitCost,
      formatDate,
      translateProductName,
      onBudgetInput,
      setIncluded,
      setQuantity,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-display {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-controls {
  display: flex;
  align-items: center;
  gap: 1.5rem;
}

.budget-slider {
  flex: 1;
  accent-color: #3b82f6;
}

.budget-unit {
  font-size: 0.75rem;
  font-weight: 600;
  color: #64748b;
}

.budget-number {
  width: 140px;
  padding: 0.5rem 0.75rem;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 0.875rem;
  color: #0f172a;
}

.hint {
  margin-top: 0.75rem;
  font-size: 0.813rem;
  color: #64748b;
}

.qty-input {
  width: 90px;
  padding: 0.375rem 0.5rem;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 0.875rem;
  color: #0f172a;
}

tr.dimmed td {
  opacity: 0.45;
}

/* Keep the inputs usable even though the rest of a dimmed row fades */
tr.dimmed td:first-child,
tr.dimmed td:nth-child(6) {
  opacity: 1;
}

.place-order-btn {
  padding: 0.5rem 1.25rem;
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.success-banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  margin-bottom: 1.5rem;
  padding: 1rem 1.25rem;
  background: #d1fae5;
  border: 1px solid #10b981;
  border-radius: 8px;
  color: #065f46;
  font-weight: 500;
}

.banner-link {
  color: #065f46;
  font-weight: 700;
  text-decoration: underline;
  white-space: nowrap;
}

.over-budget-message {
  margin-bottom: 1.5rem;
  padding: 0.75rem 1.25rem;
  background: #fee2e2;
  border: 1px solid #ef4444;
  border-radius: 8px;
  color: #991b1b;
  font-weight: 500;
}

.empty {
  padding: 1.5rem;
  color: #64748b;
  text-align: center;
}
</style>
