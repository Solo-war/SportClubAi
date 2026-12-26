import { createRouter, createWebHistory } from 'vue-router'
import AppHome from './HomeView.vue'
import LoginView from './LoginView.vue'
import QuestionnaireView from './QuestionnaireView.vue'
import CurrentPlanView from './CurrentPlanView.vue'
import ProfileView from './ProfileView.vue'
import PlanRequestView from './PlanRequestView.vue'
import PlanOptions from './PlanOptions.vue'
import StaffReviewsView from './StaffReviewsView.vue'
import WorkoutJournalView from './WorkoutJournalView.vue'
import StaffVisitsView from './StaffVisitsView.vue'
import MessagesView from './MessagesView.vue'
import StaffCampaignsView from './StaffCampaignsView.vue'
import StaffDeliveriesView from './StaffDeliveriesView.vue'
import AdminAccountsView from './AdminAccountsView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: AppHome },
    { path: '/app', component: PlanOptions },
    { path: '/app/login', component: LoginView },
    { path: '/app/questionnaire', component: QuestionnaireView },
    { path: '/app/profile', component: ProfileView },
    { path: '/app/plans/current', component: CurrentPlanView },
    { path: '/app/workouts', component: WorkoutJournalView },
    { path: '/app/messages', component: MessagesView },
    { path: '/app/plans/new', component: PlanRequestView },
    { path: '/app/plans/requests/:requestId', component: PlanRequestView },
    { path: '/staff/training/reviews', component: StaffReviewsView },
    { path: '/staff/training/visits', component: StaffVisitsView },
    { path: '/staff/engagement/campaigns', component: StaffCampaignsView },
    { path: '/admin/accounts', component: AdminAccountsView },
    { path: '/admin/campaigns', component: StaffCampaignsView, props: { admin: true } },
    { path: '/admin/deliveries', component: StaffDeliveriesView, props: { admin: true } },
    { path: '/staff/engagement/deliveries', component: StaffDeliveriesView },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
