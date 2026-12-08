<template>
  <SparesIssuePage kind="oil" />
</template>

<script setup>
// Oil Issue: the Needle / Sinker Issue page in its "oil" mode (same flow and
// acknowledgement, backed by pranera_knit/api/oil_issue.py). A separate route
// component, so moving between the two pages always mounts a fresh page.
import SparesIssuePage from '@/pages/spares-issue/SparesIssuePage.vue'
</script>
