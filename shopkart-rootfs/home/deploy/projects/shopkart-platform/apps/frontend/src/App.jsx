import { useEffect, useState } from 'react'

export default function App() {
  const [products, setProducts] = useState([])
  const [error, setError] = useState(null)
  useEffect(() => {
    fetch('/api/v1/products')
      .then(r => (r.ok ? r.json() : Promise.reject(r.status)))
      .then(setProducts)
      .catch(e => setError(`catalog unavailable (${e})`))
  }, [])
  const buy = async p => {
    const r = await fetch('/api/v1/orders', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ userId: 'user00001', amountCents: Math.round(p.price * 100) }) })
    alert(r.ok ? 'Order placed!' : `Checkout failed: HTTP ${r.status}`)
  }
  return (
    <main style={{ fontFamily: 'sans-serif', padding: 24 }}>
      <h1>ShopKart</h1>
      {error && <p style={{ color: 'crimson' }}>{error}</p>}
      <ul>{products.map(p => <li key={p.id}>{p.name} - ${p.price} <button onClick={() => buy(p)}>Buy</button></li>)}</ul>
    </main>
  )
}
