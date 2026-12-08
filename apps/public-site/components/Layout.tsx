import Head from "next/head";
import { useEffect, useRef, type ReactNode } from "react";
import { company, phoneHref } from "../lib/company";

const navigation = [
  ["Услуги", "/services"],
  ["Фасады", "/facades"],
  ["О компании", "/how-it-works"],
  ["Работы", "/#works"],
];
const moreNavigation = [
  ["Для бизнеса", "/business"],
  ["Статьи", "/articles"],
  ["Гарантия", "/guarantee"],
  ["Вопросы и ответы", "/faq"],
  ["Мастерам", "/careers"],
  ["Документы", "/documents"],
];
export function Layout({ children, title, description, path = "/", staging = false, nonce = "", noindex = false }: {
  children: ReactNode;
  callbackReady?: boolean;
  title: string;
  description?: string;
  path?: string;
  staging?: boolean;
  nonce?: string;
  noindex?: boolean;
}) {
  const menu = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const element = menu.current;
    if (!element) return;
    element.open = false;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && element.open) {
        element.open = false;
        element.querySelector("summary")?.focus();
      }
    };
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !element.contains(event.target)) element.open = false;
    };
    const desktop = window.matchMedia("(min-width: 1000px)");
    const closeOnDesktop = () => { if (desktop.matches) element.open = false; };
    document.addEventListener("keydown", closeOnEscape);
    document.addEventListener("pointerdown", closeOutside);
    desktop.addEventListener("change", closeOnDesktop);
    return () => {
      document.removeEventListener("keydown", closeOnEscape);
      document.removeEventListener("pointerdown", closeOutside);
      desktop.removeEventListener("change", closeOnDesktop);
    };
  }, [path]);
  const canonical = company.siteUrl ? new URL(path, company.siteUrl).href : "";
  const summary = description || "Бытовые, монтажные и фасадные работы в Санкт-Петербурге: монтаж карнизов и штор, сантехника, электрика, подключение техники, утепление и отделка фасадов.";
  return (
    <div className={"hm-site hm-unslop" + (path === "/" ? " hm-home" : "")}>
      <Head>
        <title>{title + " · " + company.name}</title>
        <meta name="description" content={summary} />
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <meta name="robots" content={staging || noindex ? "noindex,nofollow" : "index,follow"} />
        {canonical && <link rel="canonical" href={canonical} />}
        <meta property="og:title" content={title + " · " + company.name} />
        <meta property="og:description" content={summary} />
        <meta property="og:type" content="website" />
        <meta property="og:locale" content="ru_RU" />
        {canonical && <meta property="og:url" content={canonical} />}
        <link rel="icon" href="/unslop-mark.svg" type="image/svg+xml" />
        <link rel="preload" href="/fonts/manrope-variable.ttf" as="font" type="font/ttf" crossOrigin="anonymous" />
        {company.siteUrl && <meta property="og:image" content={new URL("/work-photos/unslop-hero.webp", company.siteUrl).href} />}
        {company.siteUrl && <script nonce={nonce} type="application/ld+json" dangerouslySetInnerHTML={{__html: JSON.stringify({
          "@context": "https://schema.org", "@type": "HomeAndConstructionBusiness",
          name: company.name, url: company.siteUrl, ...(company.phone ? { telephone: company.phone } : {}),
          email: company.email, areaServed: company.city
        }).replace(/</g, "\\u003c")}} />}
      </Head>
      <a className="hm-skip" href="#main">К содержанию</a>
      {staging && <div className="hm-stage">Тестовая версия сайта</div>}
      <header className="us-header">
        <div className="us-shell us-header-inner">
          <a className="us-brand" href="/" aria-label="Домашний мастер — главная">
            <span>Домашний <span className="us-brand-last">мастер</span></span>
          </a>
          <nav className="us-desktop-nav" aria-label="Основная навигация">
            {navigation.map(([label, url]) => <a key={url} href={url} aria-current={path === url ? "page" : undefined}>{label}</a>)}
          </nav>
          <a className="us-header-contact" href={path === "/" ? "#contacts" : "/contacts"}>Контакты</a>
          <details ref={menu} className="us-mobile-menu">
            <summary aria-label="Меню сайта"><span aria-hidden="true" className="us-menu-lines" /></summary>
            <nav aria-label="Мобильная навигация" onClick={event => {
              if (event.target instanceof Element && event.target.closest("a") && menu.current) menu.current.open = false;
            }}>
              {navigation.map(([label, url]) => <a key={url} href={url}>{label}</a>)}
              <a href={path === "/" ? "#contacts" : "/contacts"}>Контакты</a>
              <div className="us-menu-extra">{moreNavigation.slice(0, 2).map(([label, url]) => <a key={url} href={url}>{label}</a>)}</div>
              <a className="us-menu-mail" href={"mailto:" + company.email}>{company.email}</a>
            </nav>
          </details>
        </div>
      </header>
      <main id="main">{children}</main>
      <footer className="us-footer us-shell" id="contacts">
        <div className="us-footer-contact">
          <h2>Обсудим вашу задачу</h2>
          <div>
            <a className="us-footer-email" href={"mailto:" + company.email}>{company.email}</a>
            {company.phone && <a className="us-footer-phone" href={phoneHref}>{company.phone}</a>}
            <p>Санкт-Петербург<br/>ИП Шагалина И.Б.</p>
            <a className="us-privacy-link" href="/privacy">Политика конфиденциальности</a>
          </div>
        </div>
        <nav className="us-footer-nav" aria-label="Дополнительная навигация">
          {moreNavigation.map(([label, url]) => <a key={url} href={url}>{label}</a>)}
          <a href="/quality">Контроль качества</a>
          <a href="/feedback">Обратная связь</a>
        </nav>
        <div className="us-footer-bottom"><span>© {new Date().getFullYear()} Домашний мастер</span><a href="/areas">Санкт-Петербург</a></div>
      </footer>
    </div>
  );
}
export function Breadcrumbs({items, nonce: _nonce}: {items: [string, string][]; nonce: string}) {
  return <nav className="hm-shell hm-breadcrumbs" aria-label="Хлебные крошки"><a href="/">Главная</a>{items.map(([name, href]) => <span key={href}> / <a href={href}>{name}</a></span>)}</nav>;
}
