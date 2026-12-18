import type { components } from '@/types/generated/schema'

export type InvoiceLineItem = components['schemas']['InvoiceLineItem']
export type InvoiceRecognitionRecordResponse =
  components['schemas']['InvoiceRecognitionRecordResponse']
export type InvoiceRecognitionResult = InvoiceRecognitionRecordResponse
export type InvoiceRecognitionRecordListResponse =
  components['schemas']['InvoiceRecognitionRecordListResponse']
export type InvoiceRecognitionResponse = components['schemas']['InvoiceRecognitionResponse']
export type InvoiceRecognitionRecordDeleteRequest =
  components['schemas']['InvoiceRecognitionRecordDeleteRequest']
export type InvoiceRecognitionRecordDeleteResponse =
  components['schemas']['InvoiceRecognitionRecordDeleteResponse']
export type ContractCategory = components['schemas']['ContractCategory']
export type ContractGenerateRequest = components['schemas']['ContractGenerateRequest']
export type ContractItemInput = components['schemas']['ContractItemInput']
export type ContractPartyInfo = components['schemas']['ContractPartyInfo']
export type ContractRecordApiResponse = components['schemas']['ContractRecordApiResponse']
export type ContractRecordListResponse = components['schemas']['ContractRecordListResponse']
export type ContractRecordResponse = components['schemas']['ContractRecordResponse']
export type ContractTemplateMetadata = components['schemas']['ContractTemplateMetadata']
export type PurchaseApprovalRecordResponse =
  components['schemas']['PurchaseApprovalRecordResponse']
export type PurchaseApprovalRequest = Pick<
  components['schemas']['PurchaseApprovalRequest'],
  'approval_role' | 'opinion' | 'result' | 'expected_status_updated_at'
>
export type PurchaseApprovalResult = components['schemas']['PurchaseApprovalResult']
export type PurchaseApprovalRole = components['schemas']['PurchaseApprovalRole']
export type PurchaseApprovalView = components['schemas']['PurchaseApprovalView']
export type PurchaseOrderLineResponse =
  components['schemas']['PurchaseOrderLineResponse']
export type PurchaseOrderListResponse =
  components['schemas']['PurchaseOrderListResponse']
export type PurchaseRequestApiResponse =
  components['schemas']['PurchaseRequestApiResponse']
export type PurchaseRequestCategory = components['schemas']['PurchaseRequestCategory']
export type PurchaseRequestCreate = components['schemas']['PurchaseRequestCreate']
export type PurchaseRequestDeleteResult =
  components['schemas']['PurchaseRequestDeleteResult']
export type PurchaseRequestDeleteResponse =
  components['schemas']['PurchaseRequestDeleteResponse']
export type PurchaseRequestItemInput =
  components['schemas']['PurchaseRequestItemInput']
export type PurchaseRequestItemResponse =
  components['schemas']['PurchaseRequestItemResponse']
export type PurchaseRequestListResponse =
  components['schemas']['PurchaseRequestListResponse']
export type PurchaseRequestResponse = components['schemas']['PurchaseRequestResponse']
export type PurchaseRequestStatus = components['schemas']['PurchaseRequestStatus']
export type PurchaseRequestUpdate = components['schemas']['PurchaseRequestUpdate']
export type PurchaseRequestImportError =
  components['schemas']['PurchaseRequestImportError']
export type PurchaseRequestImportResult =
  components['schemas']['PurchaseRequestImportResult']
export type PurchaseRequestImportResponse =
  components['schemas']['PurchaseRequestImportResponse']
export type PurchaseRequestImportSummary =
  components['schemas']['PurchaseRequestImportSummary']
export type MaterialOptionResponse = components['schemas']['MaterialOptionResponse']
export type MaterialOptionListResponse = components['schemas']['MaterialOptionListResponse']
export type MaterialCatalogRecordResponse = components['schemas']['MaterialCatalogRecordResponse']
export type MaterialCatalogListResponse = components['schemas']['MaterialCatalogListResponse']
export type MaterialCatalogListMeta = components['schemas']['MaterialCatalogListMeta']
export type MaterialSourceConfigUpsert = components['schemas']['MaterialSourceConfigUpsert']
export type MaterialSourceConfigResponse = components['schemas']['MaterialSourceConfigResponse']
export type MaterialSourceConfigApiResponse = components['schemas']['MaterialSourceConfigApiResponse']
export type MaterialSourceProbeResponse = components['schemas']['MaterialSourceProbeResponse']
export type MaterialSourceProbeApiResponse = components['schemas']['MaterialSourceProbeApiResponse']
export type MaterialSourceSyncResult = components['schemas']['MaterialSourceSyncResult']
export type MaterialSourceSyncApiResponse = components['schemas']['MaterialSourceSyncApiResponse']
export type SupplierImportResponse = components['schemas']['SupplierImportResponse']
export type SupplierImportResult = components['schemas']['SupplierImportResult']
export type SupplierListResponse = components['schemas']['SupplierListResponse']
export type SupplierResponse = components['schemas']['SupplierResponse']
export type MaterialPriceSummary = components['schemas']['MaterialPriceSummary']
export type MaterialPriceSummaryListResponse =
  components['schemas']['MaterialPriceSummaryListResponse']
export type MaterialPriceBatch = components['schemas']['MaterialPriceBatch']
export type MaterialPriceYear = components['schemas']['MaterialPriceYear']
export type MaterialPriceDetail = components['schemas']['MaterialPriceDetail']
export type MaterialPriceDetailApiResponse =
  components['schemas']['MaterialPriceDetailApiResponse']
export type MaterialPriceFillMapping =
  components['schemas']['MaterialPriceFillMapping']
export type MaterialPriceFillRow = components['schemas']['MaterialPriceFillRow']
export type MaterialPriceFillPreview =
  components['schemas']['MaterialPriceFillPreview']
export type MaterialPriceFillPreviewApiResponse =
  components['schemas']['MaterialPriceFillPreviewApiResponse']
export type HardwarePlanStockStatus =
  components['schemas']['HardwarePlanStockStatus']
export type HardwarePlanRecognizedBy =
  components['schemas']['HardwarePlanRecognizedBy']
export type HardwarePlanStockLocation =
  components['schemas']['HardwarePlanStockLocation']
export type HardwarePlanGroupRow = components['schemas']['HardwarePlanGroupRow']
export type HardwarePlanCheckResult =
  components['schemas']['HardwarePlanCheckResult']
export type HardwarePlanCheckApiResponse =
  components['schemas']['HardwarePlanCheckApiResponse']
export type PriceImportSampleRow =
  components['schemas']['PriceImportSampleRow']
export type PriceImportPreviewSheet =
  components['schemas']['PriceImportPreviewSheet']
export type PriceImportPreview = components['schemas']['PriceImportPreview']
export type PriceImportPreviewApiResponse =
  components['schemas']['PriceImportPreviewApiResponse']
export type PriceImportResult = components['schemas']['PriceImportResult']
export type PriceImportResultApiResponse =
  components['schemas']['PriceImportResultApiResponse']
export type PlanReviewRow = components['schemas']['PlanReviewRow']
export type PlanReviewPreview = components['schemas']['PlanReviewPreview']
export type PlanReviewPreviewApiResponse =
  components['schemas']['PlanReviewPreviewApiResponse']

export type ContractLedgerSheetInfo = {
  sheet_id: string
  sheet_name: string
  recognized: boolean
  row_count: number
}

export type ContractLedgerConfigResponse = {
  id: string
  source_url: string
  spreadsheet_title: string
  sheets: ContractLedgerSheetInfo[]
  last_test_status: string
  last_test_error: string
  last_tested_at: string | null
  sync_status: string
  sync_error: string
  sync_started_at: string | null
  last_synced_at: string | null
  synced_row_count: number
}

export type ContractLedgerConfigApiResponse = {
  code: number
  message: string
  data: ContractLedgerConfigResponse | null
}

export type ContractLedgerProbeResponse = {
  spreadsheet_title: string
  sheets: ContractLedgerSheetInfo[]
}

export type ContractLedgerProbeApiResponse = {
  code: number
  message: string
  data: ContractLedgerProbeResponse | null
}

export type ContractLedgerSyncApiResponse = {
  code: number
  message: string
  data: { config: ContractLedgerConfigResponse } | null
}

export type ContractLedgerRow = {
  id: string
  sheet_id: string
  sheet_name: string
  source_row: number
  serial_no: string
  signed_on: string | null
  signed_on_text: string
  year: number | null
  month: number | null
  contract_name: string
  counterparty: string
  contract_number: string
  total_amount: string
  amount_excluding_tax: string
  taxpayer_id: string
  signer: string
  remark: string
  tax_rate: string
}

export type ContractLedgerListMeta = {
  page?: number
  page_size?: number
  total?: number
  configured?: boolean
  selected_year?: number | null
  all_years?: boolean
  years?: number[]
  months?: number[]
  signers?: string[]
  spreadsheet_title?: string
  synced_at?: string | null
  synced_row_count?: number
  sync_status?: string
}

export type ContractLedgerEntryApiResponse = {
  code: number
  message: string
  data: ContractLedgerRow | null
}

export type ContractLedgerListResponse = {
  code: number
  message: string
  data: ContractLedgerRow[]
  meta: ContractLedgerListMeta | null
}
