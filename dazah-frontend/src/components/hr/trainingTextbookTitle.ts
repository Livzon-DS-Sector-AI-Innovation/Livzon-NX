// 培训教材标题格式化（纯函数，供培训资料页各子表单共用）

// 岗位培训清单的"培训教材名称"原文可能自带《》（Excel/Word 导入时照搬原文），
// 拼接前先剥掉首尾书名号再包一层，避免出现双层书名号。
// 只在输出时归一；录入的 name 原值不动——它同时是匹配键（已培训置灰、去重、
// 按名称解析编号、计划项完成判定都依赖原值）。
export function formatTextbookTitle(name: string, code?: string | null): string {
  const clean = (name ?? '').trim().replace(/^《+/, '').replace(/》+$/, '').trim()
  return code ? `《${clean}》（${code}）` : `《${clean}》`
}
