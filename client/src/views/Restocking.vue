<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div class="card budget-card">
      <div class="card-header">
        <h3 class="card-title">{{ t('restocking.budget') }}</h3>
        <div class="budget-display">{{ currencySymbol }}{{ budget.toLocaleString() }}</div>
      </div>

      <!--
        Budget slider — debounced re-fetch on input rather than on change so the
        UI feels live, but we don't hammer the API on every pixel of drag.
      -->
      <input
        type="range"
        :min="BUDGET_MIN"
        :max="BUDGET_MAX"
        :step="BUDGET_STEP"
        v-model.number="budget"
        class="budget-slider"
      />
      <div class="budget-range-labels">
        <span>{{ currencySymbol }}{{ BUDGET_MIN.toLocaleString() }}</span>
        <span>{{ currencySymbol }}{{ BUDGET_MAX.toLocaleString() }}</span>
      </div>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else-if="recommendations">
      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.itemsRecommended') }}</div>
          <div class="stat-value">{{ recommendations.item_count }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.totalCost') }}</div>
          <div class="stat-value">{{ currencySymbol }}{{ recommendations.total_cost.toLocaleString() }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.budgetRemaining') }}</div>
          <div class="stat-value">{{ currencySymbol }}{{ recommendations.budget_remaining.toLocaleString() }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.maxLeadTime') }}</div>
          <div class="stat-value">{{ recommendations.max_lead_time_days }} <span class="stat-unit">{{ t('restocking.days') }}</span></div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendedItems') }}</h3>
          <button
            class="primary-btn"
            :disabled="!canPlaceOrder || submitting"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.submitting') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="recommendations.items.length === 0" class="empty-state">
          {{ t('restocking.noRecommendations') }}
        </div>

        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('demand.table.sku') }}</th>
                <th>{{ t('demand.table.itemName') }}</th>
                <th>{{ t('inventory.table.category') }}</th>
                <th>{{ t('demand.table.trend') }}</th>
                <th>{{ t('restocking.urgencyGap') }}</th>
                <th>{{ t('restocking.quantity') }}</th>
                <th>{{ t('inventory.table.unitCost') }}</th>
                <th>{{ t('restocking.lineTotal') }}</th>
                <th>{{ t('restocking.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in recommendations.items" :key="item.item_sku">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>{{ item.item_name }}</td>
                <td>{{ item.category }}</td>
                <td><span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span></td>
                <td>{{ item.urgency_gap }}</td>
                <td><strong>{{ item.recommended_qty }}</strong></td>
                <td>{{ currencySymbol }}{{ item.unit_cost.toFixed(2) }}</td>
                <td><strong>{{ currencySymbol }}{{ item.line_total.toLocaleString() }}</strong></td>
                <td>{{ item.lead_time_days }} {{ t('restocking.days') }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="lastSubmittedOrder" class="success-banner">
        {{ t('restocking.orderSubmitted', { orderNumber: lastSubmittedOrder.order_number }) }}
        <router-link to="/orders" class="banner-link">{{ t('restocking.viewInOrders') }}</router-link>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, onMounted, watch } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'

// Slider bounds chosen to span "low-end test" → "fully fund every gap".
// At BUDGET_MAX the recommender will normally exhaust all candidates.
const BUDGET_MIN = 1000
const BUDGET_MAX = 50000
const BUDGET_STEP = 500
const DEFAULT_BUDGET = 15000

// How long to wait after the last slider tick before re-fetching recommendations.
// 250ms is short enough to feel live but coalesces a rapid drag into one call.
const FETCH_DEBOUNCE_MS = 250

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency } = useI18n()
    const currencySymbol = computed(() => currentCurrency.value === 'JPY' ? '¥' : '$')

    const budget = ref(DEFAULT_BUDGET)
    const recommendations = ref(null)
    const loading = ref(false)
    const error = ref(null)
    const submitting = ref(false)
    const lastSubmittedOrder = ref(null)

    // Place Order is enabled only when there is at least one recommended item.
    const canPlaceOrder = computed(() =>
      recommendations.value && recommendations.value.items.length > 0
    )

    const loadRecommendations = async () => {
      try {
        loading.value = true
        error.value = null
        recommendations.value = await api.getRestockingRecommendations(budget.value)
      } catch (err) {
        error.value = 'Failed to load recommendations: ' + err.message
      } finally {
        loading.value = false
      }
    }

    // Debounce slider input so dragging doesn't fire dozens of API calls.
    let fetchTimer = null
    watch(budget, () => {
      if (fetchTimer) clearTimeout(fetchTimer)
      fetchTimer = setTimeout(loadRecommendations, FETCH_DEBOUNCE_MS)
      // Clear previous success banner — recs have changed; submission is stale.
      lastSubmittedOrder.value = null
    })

    const placeOrder = async () => {
      if (!canPlaceOrder.value) return
      try {
        submitting.value = true
        // Translate the recommendation rows into the Order.items shape the
        // backend expects. Unit_price uses the recommended unit_cost so the
        // submitted order totals match what the UI just displayed.
        const payload = {
          items: recommendations.value.items.map(it => ({
            sku: it.item_sku,
            name: it.item_name,
            quantity: it.recommended_qty,
            unit_price: it.unit_cost,
          })),
          customer: 'Internal Restock',
          status: 'Submitted',
        }
        lastSubmittedOrder.value = await api.createOrder(payload)
      } catch (err) {
        error.value = 'Failed to submit order: ' + err.message
      } finally {
        submitting.value = false
      }
    }

    onMounted(loadRecommendations)

    return {
      t,
      currencySymbol,
      budget,
      recommendations,
      loading,
      error,
      submitting,
      canPlaceOrder,
      lastSubmittedOrder,
      placeOrder,
      BUDGET_MIN,
      BUDGET_MAX,
      BUDGET_STEP,
    }
  }
}
</script>

<style scoped>
.budget-card {
  padding-bottom: 1.5rem;
}

.budget-display {
  font-size: 1.5rem;
  font-weight: 700;
  color: #2563eb;
  letter-spacing: -0.025em;
}

.budget-slider {
  width: 100%;
  margin-top: 0.5rem;
  accent-color: #2563eb;
}

.budget-range-labels {
  display: flex;
  justify-content: space-between;
  margin-top: 0.5rem;
  font-size: 0.813rem;
  color: #64748b;
}

.stat-unit {
  font-size: 1rem;
  font-weight: 500;
  color: #64748b;
}

.primary-btn {
  background: #2563eb;
  color: white;
  border: none;
  padding: 0.625rem 1.25rem;
  border-radius: 6px;
  font-weight: 600;
  font-size: 0.875rem;
  cursor: pointer;
  transition: background 0.15s ease;
}

.primary-btn:hover:not(:disabled) {
  background: #1d4ed8;
}

.primary-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}

.success-banner {
  background: #d1fae5;
  border: 1px solid #6ee7b7;
  color: #065f46;
  padding: 1rem 1.25rem;
  border-radius: 8px;
  margin-top: 1rem;
  font-weight: 500;
  display: flex;
  align-items: center;
  gap: 0.75rem;
}

.banner-link {
  color: #047857;
  text-decoration: underline;
  font-weight: 600;
}

.banner-link:hover {
  color: #065f46;
}
</style>
