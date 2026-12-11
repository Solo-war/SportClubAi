import { createRouter, createWebHistory } from 'vue-router'
import AppHome from './HomeView.vue'
import LoginView from './LoginView.vue'
import QuestionnaireView from './QuestionnaireView.vue'
import CurrentPlanView from './CurrentPlanView.vue'
import ProfileView from './ProfileView.vue'
import PlanRequestView from './PlanRequestView.vue'
import PlanOptions from './PlanOptions.vue'
import StaffReviewsView from './StaffReviewsView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: AppHome },
    { path: '/app', component: PlanOptions },
    { path: '/app/login', component: LoginView },
    { path: '/app/questionnaire', component: QuestionnaireView },
    { path: '/app/profile', component: ProfileView },
    { path: '/app/plans/current', component: CurrentPlanView },
    { path: '/app/plans/new', component: PlanRequestView },
    { path: '/app/plans/requests/:requestId', component: PlanRequestView },
    { path: '/staff/training/reviews', component: StaffReviewsView },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
