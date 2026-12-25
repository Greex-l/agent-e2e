# STUDIO-01 CLI source archive (append-only)

Raw Playwright CLI blocks and notes recorded in execution order. Tests never import this folder.

## Login

```js
await page.goto("http://127.0.0.1:58883");
```

```js
await page.getByRole('textbox', { name: '用户名' }).fill("[masked]");
```

```js
await page.getByRole('textbox', { name: '密码' }).fill("[masked]");
```

```js
await page.getByRole('button', { name: '登录' }).click();
```

```js
await page.getByRole('checkbox').check();
```

```js
await page.getByRole('button', { name: '继续' }).click();
```

```js
await page.getByTestId("create-draft").click();
```

```js
await page.getByTestId("create-draft").click();
```

```js
await page.getByTestId("create-draft").click();
```

```js
await page.getByTestId("create-draft").click();
```

