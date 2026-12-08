import { useState } from "react";
import { company } from "../lib/company";

/**
 * Approved December 2026 design, implemented with the unslop method.
 * unslop by Damir Sokolovsky (@heydamir), CC BY 4.0:
 * https://heydamir.design/unslop
 * The home page is deliberately scoped so catalogue and legal routes keep working.
 */
type Category = "curtains" | "plumbing" | "appliances" | "handyman" | "electrical" | "furniture";

type Service = {
  id: Category;
  name: string;
  summary: string;
  description: string;
  photo: string;
};

const services: Service[] = [
  {
    id: "curtains",
    name: "Карнизы и шторы",
    summary: "Установка карнизов, рулонных и римских штор",
    description: "Монтируем потолочные и настенные карнизы, рулонные и римские шторы. Перед визитом уточняем размеры, материал стены или потолка и комплект креплений.",
    photo: "hero-mobile",
  },
  {
    id: "plumbing",
    name: "Сантехника",
    summary: "Смесители и сантехническое оборудование",
    description: "Устанавливаем и заменяем смесители, унитазы и сантехническое оборудование. Заранее обсуждаем комплектацию и условия подключения, после монтажа проверяем соединения.",
    photo: "plumbing",
  },
  {
    id: "electrical",
    name: "Электрика",
    summary: "Светильники, розетки и выключатели",
    description: "Устанавливаем светильники и люстры, заменяем розетки и выключатели. Состав работ и состояние существующих выводов уточняем до визита.",
    photo: "electrical",
  },
  {
    id: "appliances",
    name: "Подключение техники",
    summary: "Стиральные и посудомоечные машины",
    description: "Подключаем стиральные и посудомоечные машины к подготовленным коммуникациям. Уточняем модель техники, расположение выводов и необходимые соединения.",
    photo: "appliances",
  },
  {
    id: "handyman",
    name: "Мелкий ремонт",
    summary: "Полки, зеркала и другие задачи по дому",
    description: "Навешиваем полки и зеркала, устанавливаем кронштейны для телевизоров и выполняем другие бытовые работы. Крепления подбираем с учётом основания и нагрузки.",
    photo: "handyman",
  },
  {
    id: "furniture",
    name: "Сборка мебели",
    summary: "Шкафы, комоды и стеллажи",
    description: "Собираем мебель по инструкции производителя. Перед выездом уточняем модель, комплектацию и необходимость крепления к стене.",
    photo: "furniture",
  },
];

const steps = [
  ["Обсуждаем задачу", "Уточняем, что нужно сделать и какие есть условия на месте"],
  ["Согласуем стоимость", "Обсуждаем объём работ, материалы и стоимость"],
  ["Назначаем мастера", "Договариваемся о дате и удобном времени"],
  ["Выполняем и проверяем", "Выполняем согласованные работы, вы принимаете результат"],
];

function Arrow({ className = "" }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M4 12h16M14 6l6 6-6 6" />
    </svg>
  );
}

/** Shared by existing category/service routes; keep this named export compatible. */
export function ServicePhoto({ category, photo, alt, hero = false }: {
  category: string;
  photo?: string;
  alt: string;
  hero?: boolean;
}) {
  const file = photo || services.find(service => service.id === category)?.photo || "curtains";
  const [fallback, setFallback] = useState(false);
  const src = fallback
    ? (hero ? "/interior.webp" : "/illustrations/" + category + ".svg")
    : "/work-photos/" + file + ".webp";
  const responsiveHero = !fallback && file === "unslop-hero";
  const size = file === "unslop-hero" ? [1448, 1086] : file === "unslop-faucet" ? [1200, 900] : [420, 240];

  return (
    <img
      className={fallback ? "hm-photo-fallback" : "hm-photo"}
      src={src}
      srcSet={responsiveHero ? "/work-photos/unslop-hero-mobile.webp 800w, /work-photos/unslop-hero.webp 1448w" : undefined}
      sizes={responsiveHero ? "(max-width: 640px) 100vw, 55vw" : undefined}
      alt={alt}
      width={size[0]}
      height={size[1]}
      loading={hero ? "eager" : "lazy"}
      fetchPriority={hero ? "high" : "auto"}
      decoding="async"
      onError={() => { if (!fallback) setFallback(true); }}
    />
  );
}

function Services() {
  return (
    <section className="ah-services ah-shell" id="services" aria-labelledby="ah-services-title">
      <div className="ah-section-heading">
        <p className="ah-eyebrow ah-corner">Услуги</p>
        <h2 id="ah-services-title">Работы для<br /> вашего дома</h2>
      </div>
      <div className="ah-service-list">
        {services.map(service => (
          <details className="ah-service" key={service.id}>
            <summary>
              <span className="ah-service-name">{service.name}</span>
              <span className="ah-service-summary">{service.summary}</span>
              <Arrow className="ah-service-arrow" />
            </summary>
            <div className="ah-service-detail">
              <p>{service.description}</p>
              <div className="ah-service-links">
                <a className="ah-text-link" href={"/categories/" + service.id}>Все услуги направления <Arrow /></a>
                <a className="ah-text-link" href={"mailto:" + company.email + "?subject=" + encodeURIComponent(service.name)}>Обсудить задачу <Arrow /></a>
              </div>
            </div>
          </details>
        ))}
      </div>
    </section>
  );
}

function Facades() {
  return (
    <section className="ah-facades" id="facades" aria-labelledby="ah-facades-title">
      <div className="ah-facade-image">
        <img src="/work-photos/unslop-facade.webp" alt="Иллюстрация отделки фасада: светлая штукатурка и деревянная облицовка" width="1536" height="1024" loading="lazy" decoding="async" />
      </div>
      <div className="ah-facade-copy">
        <p className="ah-eyebrow">Фасадные работы</p>
        <h2 id="ah-facades-title">Отделка и утепление фасадов</h2>
        <ul className="ah-facade-types" aria-label="Виды фасадных работ">
          <li>Мокрый фасад</li>
          <li>Вентилируемый фасад</li>
          <li>Утепление</li>
        </ul>
        <details className="ah-facade-details">
          <summary className="ah-text-link">Подробнее о фасадах <Arrow /></summary>
          <div className="ah-facade-description">
            <p>Подбираем состав работ под конкретный объект: основание, облицовку и задачи утепления. Объём, материалы, сроки и гарантийные условия согласуем отдельно.</p>
            <a className="ah-text-link" href="/facades">Фасадные работы <Arrow /></a>
          </div>
        </details>
      </div>
    </section>
  );
}

export function WorkGallery() {
  return (
    <section className="ah-works ah-shell" id="works" aria-labelledby="ah-works-title">
      <div className="ah-works-heading ah-corner">
        <h2 id="ah-works-title">Примеры работ</h2>
        <p className="ah-illustration-note">Иллюстрации видов работ, не фотографии выполненных заказов</p>
      </div>
      <div className="ah-works-grid">
        <figure className="ah-work ah-work-curtains">
          <div className="ah-work-image">
            <ServicePhoto category="curtains" photo="unslop-hero" alt="Иллюстрация аккуратно установленного потолочного карниза и льняных штор" />
          </div>
          <figcaption>Карнизы и шторы</figcaption>
        </figure>
        <figure className="ah-work ah-work-plumbing">
          <div className="ah-work-image">
            <ServicePhoto category="plumbing" photo="unslop-faucet" alt="Иллюстрация установленного смесителя и раковины" />
          </div>
          <figcaption>Сантехника</figcaption>
        </figure>
      </div>
    </section>
  );
}

export default function ApprovedHome() {
  return (
    <div className="unslop-home">
      <section className="ah-hero" aria-labelledby="ah-hero-title">
        <div className="ah-hero-copy">
          <p className="ah-location">Санкт-Петербург</p>
          <h1 id="ah-hero-title">От установки штор<br className="ah-hero-break" /> до отделки фасадов</h1>
          <p className="ah-hero-lede">Карнизы и шторы, электрика, сантехника и мелкий ремонт. Фасадные работы и утепление</p>
          <div className="ah-hero-actions">
            <a className="ah-button" href="#services">Посмотреть услуги <Arrow /></a>
            <a className="ah-text-link" href="#works">Примеры работ</a>
          </div>
        </div>
        <div className="ah-hero-image">
          <ServicePhoto category="curtains" photo="unslop-hero" alt="Иллюстрация петербургского интерьера с установленным потолочным карнизом и светлыми шторами" hero />
        </div>
      </section>

      <section className="ah-facts ah-shell" aria-label="Компания в цифрах">
        <dl>
          <div><dt>На рынке</dt><dd>4 года</dd></div>
          <div><dt>В команде</dt><dd>5 бригад</dd></div>
          <div><dt>Выполненных заказов</dt><dd>4&nbsp;000+</dd></div>
          <div><dt>Гарантии на бытовые работы</dt><dd>1 год</dd></div>
        </dl>
      </section>

      <Services />
      <Facades />

      <section className="ah-about ah-shell" id="about" aria-labelledby="ah-about-title">
        <h2 id="ah-about-title">О компании</h2>
        <div>
          <p>Выполняем бытовые, монтажные и фасадные работы для частных клиентов и организаций в Санкт-Петербурге.</p>
          <a className="ah-text-link" href="/how-it-works">Больше о компании <Arrow /></a>
        </div>
      </section>

      <section className="ah-process ah-shell" id="process" aria-labelledby="ah-process-title">
        <h2 className="ah-corner" id="ah-process-title">Как мы работаем</h2>
        <ol>
          {steps.map(([title, description], index) => (
            <li key={title}>
              <span className="ah-step-number" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
              <h3>{title}</h3>
              <p>{description}</p>
            </li>
          ))}
        </ol>
      </section>

      <section className="ah-business ah-shell" aria-label="Клиенты и сотрудничество">
        <div>
          <h2>Для дома и бизнеса</h2>
          <p>Квартиры, частные дома, офисы и магазины</p>
        </div>
        <div>
          <h2>Сотрудничество</h2>
          <p>Работаем с Лемана Про и Петрович</p>
          <a className="ah-text-link" href="/business">Для компаний <Arrow /></a>
        </div>
      </section>

      <WorkGallery />
    </div>
  );
}
